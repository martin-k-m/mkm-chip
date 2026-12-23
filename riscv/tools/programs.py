#!/usr/bin/env python3
"""Clocks per instruction (CPI) on small C programs, each also checked on Spike."""
import json
import sys
import zlib

import rv


def measure(sim, source):
    elf = rv.build_elf([rv.ROOT / "sw/crt0.S", source], rv.BUILD / f"programs/{source.stem}.elf",
                       flags=["-O2", "-fno-tree-loop-distribute-patterns"])
    tohost, cycles, _, steps = rv.run_core(sim, elf, max_cycles=2000000)
    wrong = rv.compare(steps, rv.run_spike(elf)) or rv.check_timing(steps)
    if tohost != 1 or wrong:
        raise SystemExit(f"{source.stem}: {wrong or 'did not finish'}")
    lost = [rv.cost(a, b) for a, b in zip(steps, steps[1:])]
    stall, flush = (sum(x) for x in zip(*lost))
    result = rv.symbol(elf, "result")
    value = next(s.data for s in reversed(steps) if s.strobe and s.addr == result)
    # The first instruction needs four extra clocks to reach WB: pipeline fill.
    assert cycles - len(steps) - stall - flush <= 4
    return {"name": source.stem, "instructions": len(steps), "cycles": cycles, "stall": stall,
            "flush": flush, "cpi": cycles / len(steps), "result": value}


def main():
    sim = rv.build_sim()
    rows = [measure(sim, s) for s in sorted((rv.ROOT / "sw").glob("*.c"))]
    print(f"{'program':10}{'instructions':>13}{'cycles':>9}{'CPI':>7}{'load-use':>10}{'flush':>8}  result")
    for r in rows:
        n = r["instructions"]
        print(f"{r['name']:10}{n:>13}{r['cycles']:>9}{r['cpi']:>7.2f}"
              f"{r['stall'] / n:>10.2f}{r['flush'] / n:>8.2f}  {r['result']:08x}")
    (rv.BUILD / "programs.json").write_text(json.dumps(rows, indent=1))
    # Three results are known without running anything on a processor.
    want = {"sieve": 303, "list": 20 * sum(range(128)), "crc32": zlib.crc32(bytes(range(256)))}
    sys.exit(any(r["result"] != want.get(r["name"], r["result"]) for r in rows))


if __name__ == "__main__":
    main()
