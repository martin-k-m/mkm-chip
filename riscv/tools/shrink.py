#!/usr/bin/env python3
"""Cuts a random program on which the core disagrees down to a short one.

It removes instruction lines and runs what is left, again and again, until no
single line and no pair of lines at most 8 apart can go (delta debugging). Labels
and data stay. The failures are those of tools/random_compare.py, and a shorter
program must fail in the same kind:

  values   a register, address, store or bus access differs from Spike, or the
           core does not finish
  timing   the values are right, the clock count differs from the model
  waits    "values", with random waits on the memory ports
  monitor  all the above agree, but a case that must never happen was seen

The same kind is not always the same bug: on a core with two bugs that both give
wrong values, the short program may show the other one.

A shorter program also counts only if it is still a fair test: Spike finishes it,
it stays inside RAM, it does not run its data as code, and it runs FENCE.I right
after every store into its own code. All registers start at 0.

usage: shrink.py SEED [PARAMETER=value ...]   shrink random program SEED on rtl/
       shrink.py bugs [names or numbers ...]  plant each bug of tools/mutants.py,
                                              shrink a failing program for it, and
                                              run the result on the core without
                                              the bug, where it must pass
"""
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import count

import mutants
import random_compare
import randprog
import rv

FOLDER = rv.BUILD / "shrink"
MODES = ("values", "timing", "waits", "monitor")
MONITOR = "must never happen"
LIMIT = 20000                     # instructions that Spike may run before a program counts as endless
SEEDS = 200                       # random programs tried to find a failing one for a planted bug
LONGEST = 10                      # make shrink-bugs fails if a result is longer than this,
NOT_SEEN = {"misaligned check drops the carry"}    # or if a bug other than these gives no failure
FENCE_I = 0x100f
# Spike's own boot code leaves an address in x5. The core starts with 0 (+zeroregs).
START = ["    li x5, 0", "body:"]
numbers = count()
lock = threading.Lock()


def ddmin(items, fails, jobs=1):
    """A short sublist of items for which fails() is still true. fails(items) must
    be true at the start. In the result no single item and no two items at most 8
    apart can be removed. The result does not depend on jobs."""
    pool = ThreadPoolExecutor(jobs)

    def first_failing(candidates):
        candidates = iter(candidates)
        while batch := [c for _, c in zip(range(jobs), candidates)]:
            for c, bad in zip(batch, pool.map(fails, batch)):
                if bad:
                    return c
        return None

    with pool:
        parts = 2
        while items:                              # remove ever smaller chunks
            size = -(-len(items) // parts)
            found = first_failing(items[:i] + items[i + size:] for i in range(0, len(items), size))
            if found is not None:
                items, parts = found, max(parts - 1, 2)
            elif size == 1:
                break
            else:
                parts = min(parts * 2, len(items))
        while True:                               # then one line, or two that need each other
            n = len(items)
            found = first_failing(
                [x for k, x in enumerate(items) if k not in (i, i + gap)]
                for gap in range(9) for i in range(n - gap))
            if found is None:
                return items
            items = found


def unfair(ref, code_end, tohost):
    """Why a disagreement on this program would prove nothing, or None. ref is what
    Spike ran. Code is [BASE, code_end)."""
    for n, s in enumerate(ref):
        if not rv.BASE <= s.pc < rv.BASE + rv.SIZE:
            return "runs outside RAM"
        if s.pc >= code_end:                      # data may hold anything, a read of mcycle too
            return "runs its data as code"
        if s.addr is None:
            continue
        if not rv.BASE <= s.addr < rv.BASE + rv.SIZE:     # Spike has devices there, the core does not
            return "accesses an address outside RAM"
        if s.data is None:
            continue
        if tohost <= s.addr < tohost + 8:
            return None if (s.addr, s.data) == (tohost, 1) else "stores something else to tohost"
        # Without FENCE.I the core may run the old instruction, and that is allowed.
        if s.addr < code_end and (n + 1 == len(ref) or ref[n + 1].insn & 0x707f != FENCE_I):
            return "writes its own code without FENCE.I"
    return "does not finish"


def clock_limit(ref, tohost, waits):
    """Clocks after which the core counts as stuck. Enough for every program that
    Spike finishes within LIMIT, or a slow one would look like a failure."""
    length = next((n for n, s in enumerate(ref) if s.addr == tohost), len(ref))
    return max(24000, 12 * length) if waits else max(8000, 4 * length)


class Case:
    """One random program, and the programs made of some of its lines."""

    def __init__(self, seed, variant=None):
        self.seed = seed
        self.variant = variant or {"PREDICT": 1, "LOAD_USE": rv.LOAD_USE, "ALIGN_ADDER": 1, "FORWARD": 1}
        self.how = {k.lower(): v for k, v in self.variant.items() if k != "ALIGN_ADDER"}
        self.program = randprog.Program(seed)
        self.lines = self.program.lines
        self.items = [i for i, line in enumerate(self.lines) if not line.endswith(":")]
        self.labels = [i for i, line in enumerate(self.lines) if line.endswith(":")]

    def text(self, keep):
        return self.program.render(START + [self.lines[i] for i in sorted([*keep, *self.labels])])

    def build(self, keep, name):
        """Assemble and run on Spike. Returns (elf, reference, why it is unfair or None)."""
        FOLDER.mkdir(parents=True, exist_ok=True)
        src = FOLDER / f"{name}.S"
        src.write_text(self.text(keep))
        elf = rv.build_elf([src], src.with_suffix(".elf"))
        ref = rv.run_spike(elf, limit=LIMIT)     # a program that was cut off does not reach tohost
        return elf, ref, unfair(ref, rv.symbol(elf, "tohost"), rv.symbol(elf, "tohost"))

    def judge(self, sim, elf, ref, mode):
        """The disagreement of this kind, or None."""
        waits = random_compare.wait_percent(self.seed) if mode == "waits" else 0
        wrong, late, _, _ = random_compare.judge(sim, elf, ref, f".{mode}", waits, self.seed + 1,
                                                 extra=("+zeroregs",), **self.how,
                                                 max_cycles=clock_limit(ref, rv.symbol(elf, "tohost"), waits))
        if mode == "timing":
            return None if wrong else late
        # The monitors are inside the testbench. They are not a comparison with Spike,
        # so a shorter program must not slide from one to the other.
        return wrong if wrong and wrong.startswith(MONITOR) == (mode == "monitor") else None

    def run(self, sim, keep, modes):
        """The first (mode, disagreement) of the program made of keep, or None."""
        with lock:
            name = f"c{next(numbers)}"
        elf, ref, why = self.build(keep, name)
        found = None
        if not why:
            found = next(((m, e) for m in modes if (e := self.judge(sim, elf, ref, m))), None)
        for f in FOLDER.glob(f"{name}.*"):
            f.unlink()
        return found

    def shrink(self, sim, mode):
        runs = count(1)

        def fails(keep):
            next(runs)
            return self.run(sim, keep, [mode]) is not None

        keep = ddmin(self.items, fails, rv.JOBS)
        return keep, next(runs) - 1

    def size(self, keep, name):
        """(instructions between the fixed start and the fixed end, the elf)."""
        elf, _, why = self.build(keep, name)
        assert not why, why
        return (rv.symbol(elf, "finish") - rv.symbol(elf, "body")) // 4, elf


def shrink(case, sim, name):
    """Shrink a failing case. Returns a row of results, or None if it does not fail."""
    start = time.time()
    found = case.run(sim, case.items, MODES)
    if not found:
        return None
    mode = found[0]
    keep, runs = case.shrink(sim, mode)
    before = case.size(case.items, f"{name}.full")[0]
    after = case.size(keep, name)[0]
    for f in FOLDER.glob(f"{name}.full.*"):
        f.unlink()
    error = case.run(sim, keep, [mode])[1]
    return {"seed": case.seed, "kind": mode, "before": before, "after": after, "runs": runs,
            "seconds": round(time.time() - start), "error": error,
            "lines": [case.lines[i].strip() for i in keep], "keep": keep}


def one(seed, variant):
    case = Case(seed, variant)
    row = shrink(case, rv.build_sim(None, None, *case.variant.values()), f"seed{seed}")
    if not row:
        print(f"seed {seed}: nothing to shrink. No failure when all registers start at 0 "
              "(in `make random` they start unknown), or not a fair test")
        return 0
    print(f"seed {seed}, {row['kind']}: {row['before']} instructions cut to {row['after']} "
          f"in {row['runs']} runs, {row['seconds']} s")
    print(*("    " + line for line in row["lines"]), sep="\n")
    print(row["error"])
    print(f"the program, with its fixed start and trap handler: {FOLDER / f'seed{seed}.S'}")
    return 1


def bugs(wanted):
    clean = rv.build_sim()
    rows, wrong = [], 0
    for i, (name, file, old, new) in enumerate(mutants.MUTANTS):
        if wanted and str(i) not in wanted and name not in wanted:
            continue
        folder = FOLDER / f"bug{i}"
        sim = rv.build_sim(mutants.broken(folder, file, old, new), folder / "sim")
        row = None
        for seed in range(SEEDS):
            case = Case(seed)
            # Look at a few seeds at a time only: most bugs show in the first one.
            if case.run(sim, case.items, MODES) and (row := shrink(case, sim, f"bug{i}")):
                break
        if not row:
            print(f"{name:45} no failure in {SEEDS} random programs", flush=True)
            rows.append({"name": name})
            continue
        # The same short program must pass without the bug, or it shows something else.
        elf, ref, why = case.build(row["keep"], f"bug{i}.clean")
        blame = why or next((e for m in MODES if (e := case.judge(clean, elf, ref, m))), None)
        for f in FOLDER.glob(f"bug{i}.clean.*"):
            f.unlink()
        wrong += blame is not None
        rows.append({"name": name, **row, "clean": blame or "passes"})
        print(f"{name:45} {row['kind']:6} seed {row['seed']:3}: {row['before']:4} -> {row['after']:3} "
              f"instructions, {row['runs']:4} runs, {row['seconds']:3} s"
              + (f"  WITHOUT THE BUG IT FAILS TOO: {blame}" if blame else ""), flush=True)
    (FOLDER / "bugs.json").write_text(json.dumps(rows, indent=1))
    short = sorted(r["after"] for r in rows if "after" in r)
    if short:
        print(f"shrunk: {len(short)} of {len(rows)} planted bugs, to {short[0]} to {short[-1]} instructions, "
              f"median {short[len(short) // 2]}; all pass without the bug: {'yes' if not wrong else 'NO'}")
    unexpected = [r["name"] for r in rows
                  if (r["name"] not in NOT_SEEN if "after" not in r else r["after"] > LONGEST)]
    for name in unexpected:
        print(f"UNEXPECTED: {name}")
    return 1 if wrong or unexpected else 0


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    if sys.argv[1] == "bugs":
        sys.exit(bugs(sys.argv[2:]))
    variant = {"PREDICT": 1, "LOAD_USE": rv.LOAD_USE, "ALIGN_ADDER": 1, "FORWARD": 1}
    for word in sys.argv[2:]:
        name, value = word.split("=")
        assert name in variant, f"no such parameter: {name}"
        variant[name] = int(value)
    sys.exit(one(int(sys.argv[1]), variant))


if __name__ == "__main__":
    main()
