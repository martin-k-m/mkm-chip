#!/usr/bin/env python3
"""What do the free tools really do with each SystemVerilog construct? Measure it.

The probes of assertions hold one that must fail and one that must hold. The other five
(cover property, clocking, queue, covergroup, constraint) test the result of the construct
and print FIRED if it is right. The result is one of
  works        it fired and the one that must hold stayed quiet, or the result was right
  IGNORED      the tool accepted the file and the construct did nothing, without a word
  ignored (W)  the same, but the tool gave warning W first
  WRONG        the assertion that must hold fired, or the result was wrong
  error        the file does not compile

  python3 run_probes.py           print the table for the tools that are installed
  python3 run_probes.py --check   also compare it with the table in ../README.md. A tool
                                  version that is not in that table is named at the end
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(HERE, "..", "README.md")

PROBES = [                       # (file, text in the table)
    ("immediate", "`assert (...)` in a clocked block"),
    ("immediate_past", "`$past` in such an assert"),
    ("property", "`assert property (@(posedge clk) ...)`"),
    ("overlap", "`\\|->`"),
    ("nonoverlap", "`\\|=>`"),
    ("delay1", "`##1`"),
    ("delay_range", "`##[1:3]`"),
    ("past", "`$past`"),
    ("stable", "`$stable`"),
    ("rose", "`$rose`"),
    ("disable_iff", "`disable iff`"),
    ("disable_iff_next", "`disable iff` with `\\|=>`, attempt began in reset"),
    ("property_decl", "named `property`"),
    ("sequence_decl", "named `sequence`"),
    ("throughout", "`throughout`"),
    ("s_eventually", "`s_eventually`"),
    ("cover_property", "`cover property`"),
    ("bind_probe", "`bind`"),
    ("two_clocks", "assertions on two unrelated clocks"),
    ("clocking", "`clocking` block"),
    ("queue", "queue"),
    ("covergroup_probe", "`covergroup`"),
    ("constraint_probe", "`randomize()` with a `constraint`"),
]


def sh(cmd, cwd):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=300)
    return p.returncode, p.stdout + p.stderr


def verdict(out, warning=""):
    if "FALSE" in out:
        return "WRONG"
    if "FIRED" in out:
        return "works"
    if "END" not in out:
        return "error at run time"
    return f"ignored ({warning})" if warning else "IGNORED"


def iverilog(probe, work, *flags):
    code, log = sh(["iverilog", "-g2012", *flags, "-I", HERE, "-o", "sim",
                    f"{HERE}/{probe}.sv", f"{HERE}/tb.sv"], work)
    if code:
        return "error", log
    out = sh(["vvp", "-n", "sim"], work)[1]
    warned = re.search(r"sorry|warning", log)
    return verdict(out, warned.group(0) if warned else ""), log + out


def yosys(probe, work):
    script = (f"read_verilog -sv -formal -I{HERE} {HERE}/{probe}.sv; prep -top probe; "
              "stat; async2sync; chformal -lower; sim -clock clk -n 30")
    code, log = sh(["yosys", "-p", script], work)
    if code and "chformal" in log.split("ERROR")[-1]:       # older yosys: nothing to lower
        code, log = sh(["yosys", "-p", script.replace("chformal -lower; ", "")], work)
    if code:
        return "error", log
    if probe == "cover_property":            # `sim` does not report covers
        return "kept for a solver" if re.search(r"\$(cover|check)\b", log) else "IGNORED", log
    fired = set(re.findall(r"(must_fail|must_hold)\b.*failed", log))
    return verdict("END" + " FIRED" * ("must_fail" in fired) + " FALSE" * ("must_hold" in fired)), log


def verilator(probe, work, *flags):
    build = ["verilator", "--binary", *flags, "--timescale", "1ns/1ns", "--top-module", "tb",
             f"-I{HERE}", "--Mdir", "obj", "-o", "sim", f"{HERE}/{probe}.sv", f"{HERE}/tb.sv"]
    warning = ""
    code, log = sh(build, work)
    if code and "%Error:" not in re.sub(r"%Error: Exiting due to \d+ warning.*", "", log):
        # only warnings stopped it: say which, and see what happens when they are waved through
        warning = "/".join(sorted(set(re.findall(r"%Warning-(\w+)", log))))
        code, more = sh(build + ["-Wno-fatal"], work)
        log += more
    if code:
        return "error", log
    out = sh([os.path.join(work, "obj", "sim"), "+verilator+seed+1"], work)[1]
    result = verdict(out, warning)
    return (f"works ({warning})" if warning and result == "works" else result), log + out


def version(cmd, pattern):
    found = re.search(pattern, sh(cmd, HERE)[1])
    return found.group(1) if found else "?"


def columns():
    """(heading, function) for every tool that is installed."""
    found = []
    if shutil.which("iverilog"):
        v = version(["iverilog", "-V"], r"version (\d+)")
        found += [(f"iverilog {v}", iverilog),
                  (f"iverilog {v} `-gsupported-assertions`",
                   lambda p, w: iverilog(p, w, "-gsupported-assertions"))]
    if shutil.which("yosys"):
        found.append((f"yosys {version(['yosys', '-V'], r'Yosys ([0-9.]+)')}", yosys))
    if shutil.which("verilator"):
        v = version(["verilator", "--version"], r"Verilator ([0-9.]+)")
        found += [(f"Verilator {v}",
                   lambda p, w: verilator(p, w, "--assert", "--coverage-user")),
                  (f"Verilator {v}, no flags", verilator)]
    return found


def readme_table():
    """{(probe text, heading): cell} from the table in the README."""
    rows = [re.split(r"(?<!\\)\|", line)[1:-1] for line in open(README) if line.startswith("|")]
    rows = [[c.strip() for c in r] for r in rows]
    start = next(i for i, r in enumerate(rows) if r[0] == "Construct")
    head, cells = rows[start], {}
    for r in rows[start + 2:start + 2 + len(PROBES)]:
        cells.update({(r[0], h): c for h, c in zip(head[1:], r[1:])})
    return head[1:], cells


def main():
    verbose = "-v" in sys.argv
    tools = columns()
    if not tools:
        sys.exit("no iverilog, yosys or verilator found")
    print("| Construct | " + " | ".join(h for h, _ in tools) + " |")
    print("|---|" + "---|" * len(tools))
    measured = {}
    for probe, text in PROBES:
        for heading, run in tools:
            with tempfile.TemporaryDirectory(prefix="probe.") as work:
                measured[text, heading], log = run(probe, work)
            if verbose:
                said = [l for l in log.splitlines() if re.search(r"rror|sorry|arning|NOTE|FALSE", l)]
                print(f"==== {probe}: {heading}: {measured[text, heading]}", *said[:6],
                      sep="\n", file=sys.stderr)
        print(f"| {text} | " + " | ".join(measured[text, h] for h, _ in tools) + " |", flush=True)
    if "--check" in sys.argv:
        head, cells = readme_table()
        compared = {k: v for k, v in measured.items() if k[1] in head}
        wrong = [k for k, v in compared.items() if cells.get(k) != v]
        for text, heading in wrong:
            print(f"README differs: {heading}, {text}: {cells.get((text, heading))}")
        skipped = [h for h, _ in tools if h not in head]
        print(f"{len(compared)} results compared with the README, {len(wrong)} differ")
        for h in skipped:
            print(f"NOT CHECKED: the README has no column for {h}")
            if os.environ.get("GITHUB_ACTIONS"):        # shows on the page of the run
                print(f"::warning::run_probes.py: no column for {h} in the README, not checked")
        sys.exit(1 if wrong or not compared else 0)


if __name__ == "__main__":
    main()
