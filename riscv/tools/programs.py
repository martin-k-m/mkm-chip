#!/usr/bin/env python3
"""Clocks per instruction (CPI) on small C programs, each also checked on Spike.

usage: programs.py [LOAD_USE: 1 or 2] [FORWARD: 1 or 0]
"""
import json
import sys
import zlib

import rv


def measure(sim, source, predict=True, load_use=rv.LOAD_USE, forward=1):
    elf = rv.build_elf([rv.ROOT / "sw/crt0.S", source], rv.BUILD / f"programs/{source.stem}.elf",
                       flags=["-O2", "-fno-tree-loop-distribute-patterns"])
    tohost, cycles, _, steps = rv.run_core(sim, elf, max_cycles=2000000)
    wrong = rv.compare(steps, rv.run_spike(elf)) or rv.check_timing(steps, predict, load_use, forward)
    if tohost != 1 or wrong:
        raise SystemExit(f"{source.stem}: {wrong or 'did not finish'}")
    lost = rv.timing(steps, predict, load_use, forward)[0]
    stall, flush = (sum(x) for x in zip(*lost))
    result = rv.symbol(elf, "result")
    value = next(s.data for s in reversed(steps) if s.strobe and s.addr == result)
    # The first instruction needs four extra clocks to reach WB: pipeline fill.
    assert cycles - len(steps) - stall - flush <= 4
    return {"name": source.stem, "instructions": len(steps), "cycles": cycles, "stall": stall,
            "flush": flush, "cpi": cycles / len(steps), "result": value}


def main():
    load_use = int(sys.argv[1]) if len(sys.argv) > 1 else rv.LOAD_USE
    forward = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    sim, plain = (rv.build_sim(predict=p, load_use=load_use, forward=forward) for p in (True, False))
    print(f"a load costs its first user {load_use} clock(s)" if forward else "no forwarding")
    rows = []
    for source in sorted((rv.ROOT / "sw").glob("*.c")):
        off = measure(plain, source, False, load_use, forward)
        r = measure(sim, source, True, load_use, forward)
        assert (off["instructions"], off["result"]) == (r["instructions"], r["result"])
        r["off_cycles"], r["off_cpi"] = off["cycles"], off["cpi"]
        rows.append(r)
    print(f"{'program':10}{'instructions':>13}{'cycles':>9}{'CPI':>7}{'waiting':>10}{'flush':>8}"
          f"{'no predictor':>14}{'CPI':>6}{'saved':>7}  result")
    for r in rows:
        n = r["instructions"]
        print(f"{r['name']:10}{n:>13}{r['cycles']:>9}{r['cpi']:>7.2f}"
              f"{r['stall'] / n:>10.2f}{r['flush'] / n:>8.2f}{r['off_cycles']:>14}{r['off_cpi']:>6.2f}"
              f"{1 - r['cycles'] / r['off_cycles']:>7.1%}  {r['result']:08x}")
    name = "programs.json" if (load_use, forward) == (rv.LOAD_USE, 1) else f"programs-{load_use}{forward}.json"
    (rv.BUILD / name).write_text(json.dumps(rows, indent=1))
    # Three results are known without running anything on a processor.
    want = {"sieve": 303, "list": 20 * sum(range(128)), "crc32": zlib.crc32(bytes(range(256)))}
    sys.exit(any(r["result"] != want.get(r["name"], r["result"]) for r in rows))


if __name__ == "__main__":
    main()
