#!/usr/bin/env python3
"""Runs the SystemVerilog testbench of the FIFO with Verilator.

  check.py design     the FIFO as it is, depth 4 and 16: nothing may fail, every cover is hit
  check.py bugs       15 planted bugs: which assertion notices each one. And one good FIFO
                      with a third flip-flop, where two assertions give a false alarm
  check.py practice   practice/my_props.sv: quiet on the good FIFO, each one catches its bug
  check.py selftest   wrong versions of the practice part must not pass
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RTL = os.path.join(ROOT, "rtl", "async_fifo.v")
SV = os.path.join(ROOT, "tb", "sv")
MINE = os.path.join(SV, "practice", "my_props.sv")
FLAGS = ["--binary", "--assert",         # --assert: older Verilator skips assertions without it
         "--coverage-user",              # without it cover property is dropped
         "--timescale", "1ps/1ps", "-Wno-WIDTHEXPAND", "-Wno-ZERODLY", "-j", "2", "--top-module", "tb_fifo_sva"]

FULL, EMPTY = "{~rgray_s2[AW:AW-1], rgray_s2[AW-2:0]}", "(rgray_next == wgray_s2)"
W_GRAY, R_GRAY = "wbin_next ^ (wbin_next >> 1);", "rbin_next ^ (rbin_next >> 1);"
W_MEM, WCROSS = "if (do_write) mem", "wgray_cross = wgray;"

# (name, [(text to find exactly once, replacement)], names that must be among the failures)
# An expected list that starts with "only" must match exactly.
BUGS = [
    ("full is not cleared by reset", [("            wfull    <= 1'b0;\n", "")], ["w_reset"]),
    ("empty is low after reset", [("rempty   <= 1'b1;", "rempty   <= 1'b0;")], ["r_reset"]),
    ("write pointer ignores full", [("winc && !wfull;", "winc;")], ["w_hold"]),
    ("read pointer ignores empty", [("rinc && !rempty;", "rinc;")], ["r_hold"]),
    ("write pointer steps by two", [("wbin + do_write", "wbin + {do_write, 1'b0}")], ["w_step"]),
    ("read pointer steps by two", [("rbin + do_read", "rbin + {do_read, 1'b0}")], ["r_step"]),
    ("binary pointers", [(W_GRAY, "wbin_next;"), (R_GRAY, "rbin_next;"),
                         (FULL, "{~rgray_s2[AW], rgray_s2[AW-1:0]}")], ["w_one_bit", "r_one_bit"]),
    ("binary code on the crossing wires", [
        (WCROSS, "wgray_cross = wbin;"), ("rgray_cross = rgray;", "rgray_cross = rbin;"),
        (f"(wgray_next == {FULL})", "(wbin_next == {~rgray_s2[AW], rgray_s2[AW-1:0]})"),
        (EMPTY, "(rbin_next == wgray_s2)")], ["w_one_bit", "r_one_bit"]),
    ("full one write late", [("(wgray_next == {~", "(wgray == {~")], ["w_no_overflow"]),
    ("empty one read late", [(EMPTY, "(rgray == wgray_s2)")], ["r_no_underflow"]),
    ("full stays while writes are asked", [("<= full_next", "<= full_next || (wfull && winc)")],
     ["w_full_drops"]),
    ("empty stays while reads are asked", [("<= empty_next", "<= empty_next || (rempty && rinc)")],
     ["r_empty_drops"]),
    ("memory is written when full", [(W_MEM, "if (winc) mem")], ["only", "data_order"]),
    ("one flip-flop synchronizer", [(FULL, FULL.replace("s2", "s1")), (EMPTY, EMPTY.replace("s2", "s1"))],
     ["only", "w_two_flops", "r_two_flops"]),
    ("Gray code made after the flip-flop", [(WCROSS, "wgray_cross = wbin ^ (wbin >> 1);")], ["only"]),
]

# Not a bug: a third flip-flop in both synchronizers. The data stays right, but the two rules
# that say how late a flag may be are written for two flip-flops, so they fail.
THIRD_FLOP = [edit for a in ("rgray", "wgray") for edit in (
    (f"reg [AW:0] {a}_s1, {a}_s2;", f"reg [AW:0] {a}_s1, {a}_s2, {a}_s3;"),
    (f"{a}_s2 <= 0;", f"{a}_s2 <= 0; {a}_s3 <= 0;"),
    (f"{a}_s2 <= {a}_s1;", f"{a}_s2 <= {a}_s1; {a}_s3 <= {a}_s2;"))]
THIRD_FLOP += [(FULL, FULL.replace("s2", "s3")), (EMPTY, EMPTY.replace("s2", "s3"))]

# (bug, edits, extra argument, the practice assertions that have to catch it)
PRACTICE = [
    ("binary pointer, read clock stopped", [(W_GRAY, "wbin_next;")], ["+STOP_RCLK"], ["my_gray"]),
    ("top bit of wgray inverted", [(W_GRAY, W_GRAY.replace(";", " ^ {1'b1, {AW{1'b0}}};"))],
     [], ["my_gray"]),
    ("empty compares one bit too few", [(EMPTY, "(rgray_next[AW-1:0] == wgray_s2[AW-1:0])")],
     [], ["my_empty", "my_word"]),
    ("memory is written when full", [(W_MEM, "if (winc) mem")], [], ["my_word"]),
]
MY_NAMES = ["my_gray", "my_empty", "my_word"]


def read(path):
    with open(path) as f:
        return f.read()


def plant(edits):
    text = read(RTL)
    for find, replacement in edits:
        if text.count(find) != 1:
            sys.exit(f"text to replace found {text.count(find)} times: {find}")
        text = text.replace(find, replacement)
    return text


def simulate(rtl, checker, aw=2, args=()):
    """Build and run. Returns (output, {failed name: count}, {cover name: count})."""
    with tempfile.TemporaryDirectory(prefix="fifo-sva.") as work:
        for name, text in (("async_fifo.v", rtl), ("checker.sv", checker)):
            with open(os.path.join(work, name), "w") as f:
                f.write(text)
        cmd = ["verilator", *FLAGS, f"-GAW={aw}", "--Mdir", "obj", "-o", "sim", "async_fifo.v",
               f"{SV}/sva_log.sv", "checker.sv", f"{SV}/tb_fifo_sva.sv"]
        build = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
        if build.returncode:
            said = (build.stdout + build.stderr).splitlines()
            sys.exit("does not compile:\n" + "\n".join([x for x in said if x.strip()][:40]))
        run = subprocess.run(["./obj/sim", "+verilator+seed+1", *args], cwd=work,
                             capture_output=True, text=True, timeout=600)
    out = run.stdout + run.stderr
    if not re.search(r"^END ", out, re.M):
        sys.exit("the simulation did not reach its end:\n" + out[-2000:])
    fails = {n: int(c) for n, c in re.findall(r"^FAILED (\w+) (\d+)", out, re.M)}
    hits = {n: int(c) for n, c in re.findall(r"^COVER (\w+) (\d+)", out, re.M)}
    return out, fails, hits


def design():
    checker, bad = read(f"{SV}/fifo_sva.sv"), False
    covers = re.findall(r'hit\("(\w+)"\)', checker)
    for aw in (2, 4):
        out, fails, hits = simulate(read(RTL), checker, aw)
        print("".join(x + "\n" for x in out.splitlines() if x.startswith(("FAIL", "END"))), end="")
        for name in covers:
            print(f"  cover {name:18} {hits.get(name, 0):6}{'' if name in hits else '  NEVER HIT'}")
        bad |= bool(fails) or set(covers) != set(hits)
    print("sva: FAILED" if bad else f"sva: {checker.count('assert property')} assertions held, "
          f"{len(covers)} of {len(covers)} covers hit, at depth 4 and 16")
    return bad


def bugs():
    checker = read(f"{SV}/fifo_sva.sv")
    names = set(re.findall(r'fail\("(\w+)"\)', checker))
    proven, bad = set(), 0
    third = ("NOT A BUG: a third flip-flop", THIRD_FLOP, ["only", "w_full_drops", "r_empty_drops"])
    for name, edits, want in BUGS + [third]:
        fails = set(simulate(plant(edits), checker)[1])
        ok = fails == set(want[1:]) if want[0] == "only" else set(want) <= fails
        bad += not ok
        proven |= fails
        first = [n for n in want if n != "only"]
        rest = sorted(fails - set(first))
        print(f"{name:35} {', '.join(first) or 'NOT SEEN by any check'}"
              + (f"  (also {', '.join(rest)})" if rest else "")
              + ("" if ok else f"  UNEXPECTED: got {sorted(fails)}"), flush=True)
    idle = sorted(names - proven)
    print(f"{len(BUGS)} planted bugs and 1 good variant, {bad} unexpected results; "
          f"{len(names - set(idle))} of {len(names)} assertions failed at least once"
          + (f"; never: {', '.join(idle)}" if idle else ""))
    return bool(bad or idle)


def practice(text, names=MY_NAMES):
    bad = False
    for name in simulate(read(RTL), text)[1]:
        bad = True
        print(f"  {name}: fails on the good FIFO, so it asks for something that is not true")
    for bug, edits, args, catchers in PRACTICE:
        wanted = [n for n in catchers if n in names]
        fails = simulate(plant(edits), text, args=args)[1] if wanted else {}
        for name in wanted:
            bad |= name not in fails
            print(f"  {name}: {'catches' if name in fails else 'does NOT catch'} \"{bug}\"")
    print("practice: not yet" if bad else "practice: all three are right")
    return bad


def selftest():
    good = read(MINE)
    start, end = "// >>> your code\n", "// <<< your code"
    head, tail = good.split(start)[0] + start, end + good.split(end)[1]
    right = '''
        my_gray: assert property (@(posedge wclk) disable iff (wrst)
            wgray == (wbin ^ (wbin >> 1))) else fail("my_gray");
        my_empty: assert property (@(posedge rclk) disable iff (rrst)
            $rose(rempty) |-> $past(rinc && !rempty)) else fail("my_empty");
        my_word: assert property (@(posedge rclk) disable iff (rrst)
            !rempty && !rinc |=> !rempty && $stable(rdata)) else fail("my_word");
    '''
    always_true = "".join(f'{n}: assert property (@(posedge wclk) 1 |-> 1) else fail("{n}");\n'
                          for n in MY_NAMES)
    gray, no_past = "wgray == (wbin ^ (wbin >> 1))", "$rose(rempty) |-> rinc"
    # (what is wrong, find, replacement, the assertion it changes)
    edits = [
        ("my_gray shifts by two", gray, gray.replace(">> 1", ">> 2"), "my_gray"),
        ("my_gray only says that one bit changes", gray, "$onehot0(wgray ^ $past(wgray))", "my_gray"),
        ("my_gray only looks at bit 0", gray, "wgray[0] == (wbin[0] ^ wbin[1])", "my_gray"),
        ("my_gray only looks at the top bit", gray, "wgray[AW] == wbin[AW]", "my_gray"),
        ("my_gray on the wrong clock", "my_gray: assert property (@(posedge wclk)",
         "my_gray: assert property (@(posedge rclk)", "my_gray"),
        ("my_empty without $past", "$rose(rempty) |-> $past(rinc && !rempty)", no_past, "my_empty"),
        ("my_empty without disable iff", "disable iff (rrst)\n            $rose", "$rose", "my_empty"),
        ("my_word with |-> instead of |=>", "|=>", "|->", "my_word"),
        ("my_word without $stable", " && $stable(rdata)", "", "my_word"),
        ("my_word forgets that rempty stays 0", "|=> !rempty && ", "|=> ", "my_word"),
    ]
    cases = [("the right answer", right, MY_NAMES, False), ("nothing written", "", MY_NAMES, True),
             ("always true", always_true, MY_NAMES, True)]
    for name, find, replacement, changed in edits:
        if right.count(find) != 1:
            sys.exit(f"selftest: {name}: text to replace found {right.count(find)} times")
        cases.append((name, right.replace(find, replacement), [changed], True))
    wrong = 0
    for name, body, names, must_fail in cases:
        print(f"-- {name}", flush=True)
        wrong += practice(head + body + tail, names) != must_fail
    print(f"selftest: {len(cases)} versions, {wrong} judged wrongly")
    return bool(wrong)


if __name__ == "__main__":
    modes = {"design": design, "bugs": bugs, "practice": lambda: practice(read(MINE)),
             "selftest": selftest}
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        sys.exit(__doc__)
    if not shutil.which("verilator"):
        sys.exit("sva: verilator is not on PATH. It needs 5.020 or newer, see tb/sv/README.md")
    sys.exit(1 if modes[sys.argv[1]]() else 0)
