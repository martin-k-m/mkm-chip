#!/usr/bin/env python3
"""A second reset in the middle of a run, while memory reads may be open.

Every random program starts, is reset at a random clock, starts again, and must
then match Spike from its first instruction to its last. The memory has a queue.

usage: reset.py [number of random programs]

The core forgets its open reads in a reset, so the memory must too. The first two
rows keep that rule in the two possible ways and must pass. The last row breaks
it on purpose: a slow memory still answers a read from before the reset, and the
core takes the answer for the one it asked for after it. That row must fail, or
this test could not see the problem.
"""
import random
import sys
from concurrent.futures import ThreadPoolExecutor

import random_compare
import rv

# (what happens, plusargs of tb/tb_core.v, % waits, may it fail)
ROWS = [
    ("memory reset with the core, 1 clock, block RAM timing", (), 0, False),
    ("memory reset with the core, 1 clock, slow memory", (), 60, False),
    ("memory not reset, but reset held 64 clocks, slow memory", ("+keepmem", "+resetlen=64"), 60, False),
    ("RULE BROKEN: memory not reset, 1 clock, slow memory", ("+keepmem",), 60, True),
]


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    sim, bad = rv.build_sim(), False
    with ThreadPoolExecutor(rv.JOBS) as pool:
        programs = list(pool.map(random_compare.make, range(count)))
        for name, extra, waits, broken in ROWS:
            def one(n):
                elf, ref = programs[n]
                at = random.Random(n).randint(5, 900)      # every program is longer than that
                tohost, _, _, steps = rv.run_core(sim, elf, ".reset", max_cycles=24000, waits=waits,
                                                  seed=n + 1, extra=(f"+reset={at}", *extra))
                wrong = rv.compare(steps, ref) or (rv.verdict(tohost) if tohost != 1 else rv.check_bus(steps))
                return wrong and f"program {n}, reset at clock {at}: {wrong}"
            wrong = [w for w in pool.map(one, range(count)) if w]
            print(f"{name:58}{count - len(wrong):>5} of {count} match Spike after the reset")
            if wrong:
                print(f"  for example {wrong[0]}")
            bad |= bool(wrong) != broken
    print("as expected" if not bad else "FAIL")
    sys.exit(bad)


if __name__ == "__main__":
    main()
