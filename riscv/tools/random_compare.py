#!/usr/bin/env python3
"""Random programs on the core and on Spike, compared instruction by instruction.

For each program: same pc, same instruction, same register written with the
same value, same memory address and data, in the same order. The core's timing
is checked too: every clock must be explained by a load-use stall or a flush.
Then the same program runs again with random waits on both memory ports. Every
value must still match Spike. Both runs also compare what the data memory saw
with what the instructions did: each access once, in order.
Then the coverage counters of all programs are added up. The run fails if a
case was never hit.

usage: random_compare.py [number of programs] [first seed] [LOAD_USE: 1 or 2]
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor

import randprog
import rv

# A case that cannot happen with this value of LOAD_USE.
IMPOSSIBLE = {1: "stall_load_in_mem", 2: "from_wb_load"}
FOLDER = rv.BUILD / "random"


def make(seed):
    """Write, assemble and run one program on Spike. Returns (elf, reference)."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    src = FOLDER / f"r{seed}.S"
    src.write_text(randprog.Program(seed).text)
    elf = rv.build_elf([src], src.with_suffix(".elf"))
    return elf, rv.run_spike(elf)


def judge(sim, elf, ref, tag="", waits=0, seed=1, load_use=rv.LOAD_USE):
    """Returns (value error or None, timing error or None, coverage, steps)."""
    tohost, cycles, cov, steps = rv.run_core(sim, elf, tag, max_cycles=24000 if waits else 8000,
                                             waits=waits, seed=seed)
    wrong = rv.compare(steps, ref)
    if not wrong and tohost != 1:
        wrong = "the program did not finish"
    wrong = wrong or rv.check_bus(steps)
    broken = [n for n, (kind, count) in cov.items() if kind == "NEVER" and count]
    if not wrong and broken:
        wrong = f"must never happen: {broken}"
    return wrong, None if waits else rv.check_timing(steps, load_use=load_use), cov, steps


def wait_percent(seed):
    """Light, medium and heavy waits, so that long quiet stretches happen too."""
    return (10, 30, 60)[seed % 3]


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    first = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    load_use = int(sys.argv[3]) if len(sys.argv) > 3 else rv.LOAD_USE
    sim = rv.build_sim(load_use=load_use)

    def one(seed):
        elf, ref = make(seed)
        wrong, late, cov, steps = judge(sim, elf, ref, load_use=load_use)
        slow, _, more, slow_steps = judge(sim, elf, ref, ".wait", wait_percent(seed), seed + 1, load_use)
        rv.add_coverage(cov, more)
        if not wrong and slow:
            wrong = "with waits: " + slow
        clocks = slow_steps[-1].cycle if slow_steps else 0
        if not (wrong or late):                   # keep the files of a failure
            for f in (elf, elf.with_suffix(".hex"), elf.with_suffix(".S")):
                f.unlink()
        return seed, wrong, late, cov, len(steps), sum(s.trap for s in steps), clocks

    total, bad, instructions, traps, slow_clocks = {}, 0, 0, 0, 0
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for seed, wrong, late, cov, n, t, c in pool.map(one, range(first, first + count)):
            instructions, traps, slow_clocks = instructions + n, traps + t, slow_clocks + c
            rv.add_coverage(total, cov)
            if wrong or late:
                bad += 1
                print(f"FAIL seed {seed}: {wrong or 'timing: ' + late}")

    cover = {n: c for n, (kind, c) in total.items() if kind == "COV"}
    assert cover.pop(IMPOSSIBLE[load_use]) == 0
    never = {n: c for n, (kind, c) in total.items() if kind == "NEVER"}
    missed = [n for n, c in cover.items() if c == 0]
    (rv.BUILD / "coverage.json").write_text(json.dumps(
        {"programs": count, "instructions": instructions, "cover": cover, "never": never}, indent=1))
    print(f"random programs: {count - bad} of {count} match Spike, "
          f"{instructions} instructions, {traps} of them trapped")
    print(f"each program ran twice: block RAM timing, then random waits "
          f"({slow_clocks / max(instructions, 1):.1f} clocks per instruction)")
    print(f"coverage: {len(cover) - len(missed)} of {len(cover)} cases hit, "
          f"rarest: {', '.join(f'{n} {c}' for n, c in sorted(cover.items(), key=lambda x: x[1])[:3])}")
    print(f"must-never cases: {len(never)}, seen {sum(never.values())} times")
    for n in (n for n, c in never.items() if c):
        print("MUST NEVER HAPPEN", n, never[n])
    for n in missed:
        print("NOT HIT", n)
    sys.exit(bool(bad or missed or any(never.values())))


if __name__ == "__main__":
    main()
