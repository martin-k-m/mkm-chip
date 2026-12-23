#!/usr/bin/env python3
"""Random programs on the core and on Spike, compared instruction by instruction.

For each program: same pc, same instruction, same register written with the
same value, same memory address and data, in the same order. The core's timing
is checked too: every clock must be explained by a load-use stall or a flush.
Then the coverage counters of all programs are added up. The run fails if a
case was never hit.

usage: random_compare.py [number of programs] [first seed]
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor

import randprog
import rv

FOLDER = rv.BUILD / "random"


def make(seed):
    """Write, assemble and run one program on Spike. Returns (elf, reference)."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    src = FOLDER / f"r{seed}.S"
    src.write_text(randprog.Program(seed).text)
    elf = rv.build_elf([src], src.with_suffix(".elf"))
    return elf, rv.run_spike(elf)


def judge(sim, elf, ref, tag=""):
    """Returns (value error or None, timing error or None, coverage, steps)."""
    tohost, _, cov, steps = rv.run_core(sim, elf, tag, max_cycles=20000)
    wrong = rv.compare(steps, ref)
    if not wrong and tohost != 1:
        wrong = "the program did not finish"
    broken = [n for n, (kind, count) in cov.items() if kind == "NEVER" and count]
    if not wrong and broken:
        wrong = f"must never happen: {broken}"
    return wrong, rv.check_timing(steps), cov, steps


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    first = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    sim = rv.build_sim()

    def one(seed):
        elf, ref = make(seed)
        wrong, late, cov, steps = judge(sim, elf, ref)
        if not (wrong or late):                   # keep the files of a failure
            for f in (elf, elf.with_suffix(".hex"), elf.with_suffix(".S")):
                f.unlink()
        return seed, wrong, late, cov, len(steps), sum(s.trap for s in steps)

    total, bad, instructions, traps = {}, 0, 0, 0
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for seed, wrong, late, cov, n, t in pool.map(one, range(first, first + count)):
            instructions, traps = instructions + n, traps + t
            rv.add_coverage(total, cov)
            if wrong or late:
                bad += 1
                print(f"FAIL seed {seed}: {wrong or 'timing: ' + late}")

    cover = {n: c for n, (kind, c) in total.items() if kind == "COV"}
    never = {n: c for n, (kind, c) in total.items() if kind == "NEVER"}
    missed = [n for n, c in cover.items() if c == 0]
    (rv.BUILD / "coverage.json").write_text(json.dumps(
        {"programs": count, "instructions": instructions, "cover": cover, "never": never}, indent=1))
    print(f"random programs: {count - bad} of {count} match Spike, "
          f"{instructions} instructions, {traps} of them trapped")
    print(f"coverage: {len(cover) - len(missed)} of {len(cover)} cases hit, "
          f"rarest: {', '.join(f'{n} {c}' for n, c in sorted(cover.items(), key=lambda x: x[1])[:3])}")
    print(f"must-never cases: {len(never)}, seen {sum(never.values())} times")
    for n in missed:
        print("NOT HIT", n)
    sys.exit(bool(bad or missed or any(never.values())))


if __name__ == "__main__":
    main()
