#!/usr/bin/env python3
"""Checks the core with riscv-formal: a solver searches for a broken instruction.

Each check asks: is there any program, any memory answer and any register content
for which the instruction that finishes in clock N breaks the rule? N is the depth
in formal/checks.cfg. "no counterexample" says nothing about later clocks: it is a
bounded search, not a proof.

usage: formal.py design    every check on the real core; one counterexample fails the run
       formal.py bugs      planted bugs: does the named check find a counterexample?
Needs sby, yosys and a solver on the PATH (.github/workflows/riscv-formal.yml).
"""
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import mutants
import rv

URL = "https://github.com/YosysHQ/riscv-formal"
COMMIT = "c992aa61fdfe0846c5ed90324c596202a1c69b76"
HOME = rv.DEPS / "riscv-formal"
LIMIT = 1500             # seconds for one check
CORE = mutants.CORE

# Bugs that the simulation list in mutants.py does not have.
EXTRA = [
    ("a stalled instruction runs twice", CORE, "id_valid && !stall && !redirect && !rst",
     "id_valid && !redirect && !rst"),
    ("ID takes the next word during a stall", CORE, "else if (!stall) begin\n            id_valid <= 1'b1;",
     "else if (stall) id_insn <= imem_rdata;\n        else begin\n            id_valid <= 1'b1;"),
    ("stall does not look at ex_valid", CORE, "assign stall = ex_valid && ex_load", "assign stall = ex_load"),
    ("trapped store still writes memory", CORE, "ex_valid && !trap && ex_store", "ex_valid && ex_store"),
    ("opcode 0 is not illegal", mutants.DEC, "default: illegal = 1;\n        endcase\n    end",
     "7'b0000000: ;\n            default: illegal = 1;\n        endcase\n    end"),
]
EDITS = {name: edit for name, *edit in mutants.MUTANTS + EXTRA}

# (planted bug, the check that looks at it, is a counterexample expected)
BUGS = [
    ("no forwarding from MEM to rs1", "reg", True),
    ("no forwarding from WB to rs2", "reg", True),
    ("WB wins over MEM (older value)", "reg", True),
    ("no register file bypass for rs2", "reg", True),
    ("no load-use stall", "reg", True),
    ("load-use stall ignores rs2", "reg", True),
    ("trapped load still writes rd", "reg", True),
    ("x0 is forwarded from MEM", "insn_add", True),
    ("jump does not flush ID", "pc_fwd", True),
    ("jump does not flush IF", "pc_bwd", True),
    ("stall beats a trap", "pc_fwd", True),
    ("a stalled instruction runs twice", "pc_fwd", True),
    ("predictor: not-taken guess is never checked", "insn_beq", True),
    ("predictor: a non-jump is never checked", "insn_addi", True),
    ("branch compares the old rs2", "insn_blt", True),
    ("branch offset is not sign-extended", "insn_bne", True),
    ("JALR keeps bit 0 of the target", "insn_jalr", True),
    ("LB is not sign-extended", "insn_lb", True),
    ("SH always writes the low half", "insn_sh", True),
    ("SRA shifts in zeros", "insn_sra", True),
    ("opcode 0 is not illegal", "ill", True),
    ("ID takes the next word during a stall", "bus_imem", True),
    ("trapped store still writes memory", "bus_dmem", True),
    ("stall does not look at ex_valid", "liveness", True),
    # Outside what these checks can see.
    ("FENCE.I does not flush", "pc_fwd", False),
    ("stall after every load", "liveness", False),
]


def fetch():
    if not (HOME / ".git").exists():
        rv.run(["git", "init", "-q", HOME])
        rv.run(["git", "-C", HOME, "remote", "add", "origin", URL])
    rv.run(["git", "-C", HOME, "fetch", "-q", "--depth", "1", "origin", COMMIT])
    rv.run(["git", "-C", HOME, "checkout", "-q", COMMIT])


def generate(name, edit=None):
    """Put the core (with one bug, if asked) in riscv-formal and write its check files."""
    folder = HOME / "cores" / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    for src in rv.RTL:
        text = src.read_text()
        if edit and src.name == edit[0]:
            assert text.count(edit[1]) == 1, f"{name}: the text to change must appear once"
            text = text.replace(edit[1], edit[2])
        (folder / src.name).write_text(text)
    for file in ("wrapper.sv", "checks.cfg"):
        shutil.copy(rv.ROOT / "formal" / file, folder)
    rv.run([sys.executable, "../../checks/genchecks.py"], cwd=folder)
    return folder / "checks"


def solve(folder, check):
    """Returns (PASS, FAIL or what else happened, seconds, the solver's log)."""
    start = time.time()
    p = subprocess.run(["timeout", str(LIMIT), "sby", "-f", f"{check}.sby"], cwd=folder,
                       capture_output=True, text=True)
    status = folder / check / "status"
    word = "TIMEOUT" if p.returncode == 124 else status.read_text().split()[0] if status.exists() else "ERROR"
    return word, time.time() - start, p.stdout + p.stderr


def depth(folder, check):
    """The clock whose instruction is checked."""
    return int(re.search(r"^skip (\d+)", (folder / f"{check}.sby").read_text(), re.M)[1])


def design():
    folder = generate("rv32_core")
    checks = sorted(p.stem for p in folder.glob("*.sby"))
    # the slow ones first, so that no processor idles at the end
    checks.sort(key=lambda c: c.startswith("insn_"))
    bad = 0

    def job(check):
        return check, *solve(folder, check)

    with ThreadPoolExecutor(rv.JOBS) as pool:
        for check, word, seconds, log in pool.map(job, checks):
            bad += word != "PASS"
            verdict = {"PASS": "no counterexample", "FAIL": "COUNTEREXAMPLE"}.get(word, word)
            if check == "cover" and word == "PASS":
                verdict = "every case reached"
            print(f"{check.removesuffix('_ch0'):12} clock {depth(folder, check)}  {verdict:20} {seconds:5.0f} s", flush=True)
            if word != "PASS":
                print(log[-3000:], flush=True)
    insns = sum(c.startswith("insn_") for c in checks)
    print(f"formal: {len(checks) - bad} of {len(checks)} checks pass ({insns} instructions, "
          f"{len(checks) - insns} others). Bounded: nothing is said about later clocks")
    return not bad and insns == 37


def bugs():
    def job(item):
        number, (name, check, _) = item
        folder = generate(f"bug{number}", EDITS[name])
        return solve(folder, f"{check}_ch0")

    good = found = 0
    print(f"{'planted bug':46}{'check':12}result")
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for (name, check, want), (word, seconds, log) in zip(BUGS, pool.map(job, enumerate(BUGS))):
            ok = word == ("FAIL" if want else "PASS")
            good += ok
            found += word == "FAIL"
            verdict = {"PASS": "nothing found", "FAIL": "counterexample"}.get(word, word)
            print(f"{name:46}{check:12}{verdict:16}{seconds:4.0f} s{'' if ok else '  UNEXPECTED'}", flush=True)
            if word not in ("PASS", "FAIL"):
                print(log[-3000:], flush=True)
    wanted = sum(want for *_, want in BUGS)
    print(f"formal: a counterexample for {found} of {wanted} planted bugs that these checks should see. "
          f"{len(BUGS) - wanted} more are outside what they can see")
    return good == len(BUGS)


if __name__ == "__main__":
    if sys.argv[1:] not in (["design"], ["bugs"]):
        sys.exit(__doc__)
    fetch()
    sys.exit(not (design() if sys.argv[1] == "design" else bugs()))
