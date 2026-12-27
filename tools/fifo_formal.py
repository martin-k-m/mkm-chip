#!/usr/bin/env python3
"""Formal check of rtl/async_fifo.v with yosys, yosys-smtbmc and z3.

The properties are in formal/async_fifo_props.vh. This script puts them into a scratch
copy of the module (build/formal/*.v), turns that into logic with yosys, and asks the
solver. Three kinds of question:

  bmc        is there a way to break a property within N steps after the start?
  cover      is there a way to reach an interesting case within N steps?
  induction  if the properties held for K steps in a row, from ANY state, can the next
             step break one? If not, and bmc finds nothing in the first steps, they hold
             for ever. This needs the helper facts at the end of the properties file.

Usage: python3 tools/fifo_formal.py design    the real FIFO: bmc, cover, induction
       python3 tools/fifo_formal.py bugs      planted bugs: which give a counterexample?
       python3 tools/fifo_formal.py trace     save one counterexample for the figure
Needs yosys, yosys-smtbmc and z3 on the PATH.
"""
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from fifo_mutation_check import MUTANTS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "build", "formal")
TRACE = os.path.join(ROOT, "formal", "binary-pointers-trace.json")

BMC_STEPS = 18       # longest trace that is searched when nothing is expected to break
BUG_STEPS = 30       # the same for a planted bug that should be caught (stops at the first hit)
COVER_STEPS = 40     # longest trace that is searched for a cover
K = 4                # length of the induction step
BASE_STEPS = 12      # induction base case; K steps would be enough
JOBS = 4             # solver runs at the same time

PROPERTIES = ["no_write_when_full", "no_read_when_empty", "order_and_value", "count_in_range",
              "empty_not_stuck", "full_not_stuck",
              "write_pointer_one_bit", "read_pointer_one_bit"]
COVERS = ["full_reached", "empty_after_full", "both_pointers_wrap", "followed_word_out",
          "a_bit_arrives_late", "read_jumps_by_depth"]

EDITS = {name: edits for name, edits, _, _ in MUTANTS}
EDITS["full-one-word-early"] = [
    ("(wgray_next == {~", "(((wbin_next + 1'b1) ^ ((wbin_next + 1'b1) >> 1)) == {~")]

# Two bugs in the handshake: the flags say yes, but the design does nothing.
EDITS["drops-every-A5-byte"] = [
    ("do_write   = winc && !wfull;", "do_write   = winc && !wfull && (wdata != 8'hA5);")]
EDITS["sometimes-ignores-a-read"] = [     # while a new write pointer is on its way
    ("do_read    = rinc && !rempty;", "do_read    = rinc && !rempty && (wgray_s1 == wgray_s2);")]


def replace_once(text, find, new):
    if text.count(find) != 1:
        sys.exit(f"fifo_formal: found {text.count(find)} times, expected once: {find}")
    return text.replace(find, new)


def build(name, aw=2, defines=(), edits=(), props_edits=()):
    """Write design + properties to build/formal/<name>.v and compile it to <name>.smt2."""
    os.makedirs(WORK, exist_ok=True)
    with open(os.path.join(ROOT, "rtl", "async_fifo.v")) as f:
        rtl = f.read()
    with open(os.path.join(ROOT, "formal", "async_fifo_props.vh")) as f:
        props = f.read()
    for find, new in edits:
        rtl = replace_once(rtl, find, new)
    for find, new in props_edits:
        props = props.replace(find, new)
    for side in ("wgray", "rgray"):         # the crossing goes through the wire model
        rtl = replace_once(rtl, f"{side}_cross = {side};",
                           f"{side}_wire, {side}_cross = {side}_wire;")
    path = os.path.join(WORK, name)
    with open(path + ".v", "w") as f:
        f.write(replace_once(rtl, "endmodule", props + "endmodule"))
    flags = " ".join("-D" + d for d in defines)
    # clk2fflogic is the multiclock step: every flip-flop now runs on the solver's own
    # step and looks for an edge of its own clock.
    script = (f"read_verilog -formal {flags} {path}.v; chparam -set AW {aw} async_fifo; "
              "prep -top async_fifo; memory_nordff; clk2fflogic; opt -full; "
              f"write_smt2 -wires {path}.smt2")
    done = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit(f"fifo_formal: yosys failed on {name}\n{done.stdout}{done.stderr}")
    return path


def solve(path, steps, mode=(), vcd=None):
    """Run yosys-smtbmc. Returns (passed, last step looked at, its output, seconds)."""
    command = ["yosys-smtbmc", "-s", "z3", "--noprogress", "-t", str(steps), *mode]
    if vcd:
        command += ["--dump-vcd", vcd]
    start = time.time()
    out = subprocess.run(command + [path + ".smt2"], capture_output=True, text=True).stdout
    verdict = re.search(r"Status: (\w+)", out)
    if not verdict or verdict.group(1) not in ("PASSED", "FAILED"):
        sys.exit(f"fifo_formal: no verdict for {path}\n{out[-2000:]}")
    seen = re.findall(r"in step (\d+)", out)
    return verdict.group(1) == "PASSED", int(seen[-1]) if seen else 0, out, time.time() - start


def broken(out):
    """Names of the properties that a counterexample breaks."""
    lines = [line for line in out.splitlines() if "Assert failed" in line]
    return [p for p in PROPERTIES if any(re.search(rf"\b{p}\b", line) for line in lines)]


def reached(out):
    """{cover name: step at which it was reached}"""
    found = {}
    for line in out.splitlines():
        if "Reached cover" in line:
            step = int(re.search(r"in step (\d+)", line).group(1))
            for name in COVERS:
                if re.search(rf"\b{name}\b", line):
                    found[name] = step
    return found


def induction(name, aw, edits=(), props_edits=()):
    """Base case and induction step. True only if both pass."""
    path = build(name, aw, ["HELPERS"], edits, props_edits)
    base, _, _, t1 = solve(path, BASE_STEPS)
    step, _, _, t2 = solve(path, K, ["-i"])
    return base, step, t1 + t2


def check_design():
    ok = True
    path = build("design")
    passed, step, out, seconds = solve(path, BMC_STEPS)
    ok &= passed
    print(f"bmc        depth 4:  {'no property broken' if passed else 'BROKEN ' + str(broken(out))} "
          f"in the first {BMC_STEPS} steps ({seconds:.0f} s). Bounded: says nothing about later steps")
    _, _, out, seconds = solve(path, COVER_STEPS, ["-c"])
    found = reached(out)
    for name in COVERS:
        ok &= name in found
        print(f"cover      depth 4:  {name:20} "
              + (f"reached at step {found[name]}" if name in found else "NOT REACHED"))
    for aw in (2, 4):
        base, step, seconds = induction(f"induction_{1 << aw}", aw)
        ok &= base and step
        print(f"induction  depth {1 << aw}: {' ' if aw < 4 else ''}base case {BASE_STEPS} steps "
              f"{'passes' if base else 'FAILS'}, induction step (k = {K}) "
              f"{'passes' if step else 'FAILS'} ({seconds:.0f} s)"
              + (": holds for any number of steps" if base and step else ""))
    print("fifo_formal: design ok" if ok else "fifo_formal: design FAILED")
    return ok


# What must happen to each planted bug, with ideal wires and with late bits. The one-bit
# rule for the pointers is switched off here, so a bug must show in what the FIFO does.
# None means no property is broken within BMC_STEPS.
CAUGHT, MISSED = True, False
EXPECTED = [
    ("unchanged design", MISSED, MISSED),
    ("binary-pointers", MISSED, CAUGHT),
    ("full-inverts-only-the-top-bit", CAUGHT, CAUGHT),
    ("full-one-write-late", CAUGHT, CAUGHT),
    ("empty-one-read-late", CAUGHT, CAUGHT),
    ("empty-ignores-the-top-bit", CAUGHT, CAUGHT),
    ("full-one-word-early", CAUGHT, CAUGHT),
    ("drops-every-A5-byte", CAUGHT, CAUGHT),
    ("sometimes-ignores-a-read", CAUGHT, CAUGHT),
    ("one-flip-flop-synchronizer", MISSED, MISSED),
]


# This one needs a long trace: fill, read three words, then wait. Going there one step at
# a time takes z3 very long, so the check starts at this step. The trace found is real,
# but a shorter one may exist.
START_AT = {"empty-ignores-the-top-bit": 26}


def check_bugs():
    def run(job):
        name, defines, steps = job
        path = build(name.replace(" ", "-") + "_" + "_".join(defines), 2, defines, EDITS.get(name, ()))
        return solve(path, f"{START_AT[name]}:{steps}" if name in START_AT else steps)

    ideal, late = ["NO_GRAY_CHECK", "IDEAL_WIRES"], ["NO_GRAY_CHECK"]
    jobs = []
    for name, want_ideal, want_late in EXPECTED:
        jobs += [(name, ideal, BUG_STEPS if want_ideal else BMC_STEPS),
                 (name, late, BUG_STEPS if want_late else BMC_STEPS)]
    with ThreadPoolExecutor(JOBS) as pool:
        results = list(pool.map(run, jobs))
    ok = True

    def cell(result):
        passed, step, out, _ = result
        return (("nothing found" if passed else f"{'+'.join(broken(out))} at step {step}")
                + f" ({result[3]:.0f} s)")

    print(f"Bounded search, depth 4, one-bit rule off. \"nothing found\" means within {BMC_STEPS} steps")
    print(f"{'planted bug':31} {'ideal wires':34} late bits")
    for i, (name, want_ideal, want_late) in enumerate(EXPECTED):
        a, b = results[2 * i], results[2 * i + 1]
        good = (not a[0], not b[0]) == (want_ideal, want_late)
        ok &= good
        print(f"{name:31} {cell(a):34} {cell(b)}{'' if good else '  UNEXPECTED'}")

    print("\nThe two that slipped through somewhere above")
    passed, step, out, _ = run(("binary-pointers", ["IDEAL_WIRES"], BMC_STEPS))
    good = not passed and any("one_bit" in p for p in broken(out))
    ok &= good
    print(f"binary-pointers, ideal wires, one-bit rule on: "
          f"{'nothing found' if passed else '+'.join(broken(out)) + f' at step {step}'}")

    # the helper facts name the second flip-flop, so they get the same edit as the design
    one = [("rgray_s2)", "rgray_s1)"), ("wgray_s2)", "wgray_s1)")]
    base, step, _ = induction("one_ff", 2, EDITS["one-flip-flop-synchronizer"], one)
    ok &= base and step
    print(f"one-flip-flop-synchronizer, induction: {'passes' if base and step else 'FAILS'}. "
          "No longer search would find it: metastability is not in the model")
    print("fifo_formal: planted bugs as expected" if ok else "fifo_formal: planted bugs FAILED")
    return ok


# Signals the figure needs (tools/plot_formal.py)
SIGNALS = ["wclk", "wgray", "wgray_wire", "rclk", "wgray_s1", "wgray_s2", "rempty", "rinc",
           "words_in", "words_out", "ready"]


def read_vcd(path):
    """{signal: [its value at every solver step, as a bit string]}"""
    names, now, steps = {}, {}, []          # VCD id -> (name, width); current values; result
    with open(path) as f:
        for line in f:
            word = line.split()
            if not word:
                continue
            if word[0] == "$var":
                names[word[3]] = (word[4], int(word[2]))
            elif word[0][0] == "b" and word[1] in names:
                name, width = names[word[1]]
                now[name] = word[0][1:].zfill(width)
                if steps:
                    steps[-1][name] = now[name]
            elif word[0][0] == "#" and int(word[0][1:]) % 10 == 0:   # yosys-smtbmc: 10 per step
                steps.append(dict(now))
    return {name: [step[name] for step in steps] for name in SIGNALS}


def save_trace():
    path = build("trace", 2, ["NO_GRAY_CHECK"], EDITS["binary-pointers"])
    passed, step, out, _ = solve(path, BUG_STEPS, vcd=path + ".vcd")
    if passed:
        sys.exit("fifo_formal: no counterexample for binary-pointers")
    signals = read_vcd(path + ".vcd")
    with open(TRACE, "w", newline="\n") as f:
        json.dump({"bug": "binary-pointers", "broken": broken(out), "step": step,
                   "signals": signals}, f, indent=1)
        f.write("\n")
    print(f"fifo_formal: {'+'.join(broken(out))} broken at step {step}, "
          f"trace saved to {os.path.relpath(TRACE, ROOT)}")
    for name, values in signals.items():
        print(f"{name:12}", " ".join(f"{v:>4}" for v in values))
    return True


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    commands = {"design": check_design, "bugs": check_bugs, "trace": save_trace}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    sys.exit(0 if commands[sys.argv[1]]() else 1)
