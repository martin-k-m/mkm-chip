#!/usr/bin/env python3
"""Traps and CSRs in simulation: the official machine-mode tests (rv32mi) and the
directed test sw/traps.S, with block RAM timing and with random waits.

usage: traps.py        both on the core, for every variant of SOC.md
       traps.py bugs   which of the planted trap bugs does each of the two notice?
The formal check of the same rules is formal/traps.sv.
"""
import sys
from concurrent.futures import ThreadPoolExecutor

import mutants
import run_riscv_tests
import rv

# These four need registers that this core does not have, so they cannot pass.
ABSENT = {"breakpoint": "debug triggers", "zicntr": "cycle and instret",
          "instret_overflow": "minstret", "pmpaddr": "memory protection"}
RUNS = [(0, 1)] + [(w, s) for w in (10, 40, 70) for s in range(1, 9)]     # (% waits, seed)


def official():
    names = [n for n in run_riscv_tests.names("rv32mi") if n not in ABSENT]
    with ThreadPoolExecutor(rv.JOBS) as pool:
        return dict(zip(names, pool.map(lambda n: run_riscv_tests.build(n, "rv32mi"), names)))


def directed(sim, elf, tag=""):
    """The failures of sw/traps.S as (% waits, seed, number of the case)."""
    def one(run):
        tohost = rv.run_core(sim, elf, tag, trace=False, max_cycles=20000, waits=run[0], seed=run[1])[0]
        return None if tohost == 1 else (*run, "no end" if tohost is None else f"case {tohost >> 1}")
    with ThreadPoolExecutor(rv.JOBS) as pool:
        return [r for r in pool.map(one, RUNS) if r]


def design(tests, elf):
    failed = False
    for name, values in (("default", (1, 1, 1, 1)), ("no predictor", (0, 1, 1, 1)), ("ALIGN_ADDER = 0", (1, 1, 0, 1)),
                         ("LOAD_USE = 2", (1, 2, 1, 1)), ("no forwarding", (1, 1, 1, 0))):
        sim = rv.build_sim(None, None, *values)
        bad = [run_riscv_tests.failures(sim, tests, waits=w) for w in (0, 40)]
        mine = directed(sim, elf)
        failed |= bool(bad[0] or bad[1] or mine)
        print(f"{name:16} rv32mi-p: {len(tests) - len(bad[0])} of {len(tests)} passed, with 40 % random waits "
              f"{len(tests) - len(bad[1])} of {len(tests)}; sw/traps.S: {len(RUNS) - len(mine)} of {len(RUNS)} runs passed")
        for problem in (*bad[0], *bad[1], *mine):
            print("  FAIL", problem)
    print("rv32mi tests left out:", ", ".join(f"{n} ({why})" for n, why in ABSENT.items()))
    return failed


def bugs(tests, elf):
    missed, by = 0, [0, 0]
    print(f"{'planted bug':48}{'rv32mi':>8}   sw/traps.S")
    for i, (name, *edit) in enumerate(mutants.TRAP_MUTANTS):
        folder = rv.BUILD / f"trap-mutants/{i}"
        sim = rv.build_sim(mutants.broken(folder, *edit), folder / "sim")
        a = set(run_riscv_tests.failures(sim, tests, f".t{i}")) | set(run_riscv_tests.failures(sim, tests, f".t{i}", waits=40))
        a = {x.split()[0] for x in a}
        b = directed(sim, elf, f".t{i}")
        by[0] += bool(a)
        by[1] += bool(b)
        missed += not (a or b)
        print(f"{name:48}{len(a):>5}/{len(tests)}   " + (f"{b[0][2]}, {len(b)} of {len(RUNS)} runs" if b else "missed")
              + ("" if a or b else "   MISSED BY BOTH"), flush=True)
    n = len(mutants.TRAP_MUTANTS)
    print(f"planted trap bugs caught: {n - missed} of {n} (rv32mi {by[0]}, sw/traps.S {by[1]})")
    return bool(missed)


if __name__ == "__main__":
    what = {(): design, ("bugs",): bugs}.get(tuple(sys.argv[1:])) or sys.exit(__doc__)
    sys.exit(what(official(), rv.build_elf([rv.ROOT / "sw/traps.S"], rv.BUILD / "traps.elf")))
