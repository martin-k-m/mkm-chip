#!/usr/bin/env python3
"""Interrupts in simulation. An interrupt must be invisible to the program that it interrupts.

  irq.py sweep         sw/irq.S runs once undisturbed. Then once for every clock of that run, with the
                       interrupt line going up in that clock. With LOAD_USE 1 and 2, each with block RAM timing
                       and with random waits on both memory ports
  irq.py random [n]    random programs with interrupts at random times, against Spike, which gets none.
                       With LOAD_USE 1 and 2, with and without waits
  irq.py bugs          planted bugs: which of the two notices them?
  irq.py old           the tests that were there before, on the core with IRQ = 1 and a quiet line

What is compared, after the instructions of the handler are taken out: every instruction in order with
its pc, its result, its address and its data. In the sweep also all registers and the data memory at the end. The
memory must have seen every load and store of the trace exactly once, in order.
What is checked in the trace itself, by `follow`: an interrupt is taken only when mstatus and mie allow it, and at
the first instruction where it can be. mepc is the pc of the next instruction of the program. The other CSRs
read what the privileged specification says. minstret counts what finished and nothing else.
"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import mutants
import randprog
import run_riscv_tests
import rv
import traps

MRET, FOLDER = 0x30200073, rv.BUILD / "irq"
CAUSE, MEIE, MIE, MPIE, MPP = 0x8000000b, 0x800, 0x8, 0x80, 0x1800
CSRS = {0x300: "mstatus", 0x304: "mie", 0x341: "mepc", 0x342: "mcause", 0x343: "mtval", 0x344: "mip", 0xb02: "minstret"}
WAITS = [(0, 1), (30, 1), (60, 2)]                                       # (% waits, seed) of the sweep


def simulate(sim, elf, *options, max_cycles=20000):
    """One run. Returns (tohost or None, steps, the lines of +regs). The trace comes through a pipe, so that
    thousands of runs write nothing to the disk."""
    p = subprocess.run(["vvp", "-n", str(sim), f"+hex={elf.with_suffix('.hex')}", "+trace=/dev/stderr", f"+max={max_cycles}",
                        *options], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    done = re.search(r"DONE tohost=([0-9a-f]+) ", p.stdout)
    return int(done[1], 16) if done else None, rv.read_trace(p.stderr.splitlines()), re.findall(r"^REG .*", p.stdout, re.M)


def follow(steps, vector, ack):
    """Takes the interrupts out of a run. Returns (what is wrong or None, the steps of the program, how many interrupts,
    the longest wait in clocks between a line that goes up while interrupts are on and the first step of the handler)."""
    main, taken, slowest = rv.Steps(), 0, 0
    regs, stopped = [0] * 32, None                                       # stopped: the pc that the handler read in mepc
    csr = {"mstatus": 0, "mie": 0, "mepc": 0, "mcause": 0, "mtval": 0}   # what they must hold now
    known = {"mepc", "mcause", "mtval"}                                  # and those of them that this model knows
    pending = None                                                       # clock in which the line went up
    inside, back, retired, since = False, None, 0, None
    ups = list(steps.irqs)
    for i, s in enumerate(steps):
        where = f"instruction {i} at pc {rv.hexa(s.pc)}, clock {s.cycle}"
        if None in (s.pc, s.insn, s.value):
            return f"{where}: unknown (x)", main, taken, slowest
        while ups and pending is None and ups[0] < s.cycle:
            pending, since = ups.pop(0), None
        enabled = csr["mstatus"] & MIE and csr["mie"] & MEIE
        entry = s.pc == vector and i > 0 and not steps[i - 1].trap
        if entry:
            if not enabled or pending is None:
                return f"{where}: an interrupt that must not be taken now", main, taken, slowest
            taken, inside, back = taken + 1, True, None
            slowest = max(slowest, s.cycle - max(pending, since or 0))
            csr.update(mstatus=MPIE, mcause=CAUSE, mtval=0)
            known -= {"mepc"}                                            # until the program goes on
        elif enabled and pending is not None and i > 1 and steps[i - 2].cycle > pending:
            # An instruction is in EX when the one two places ahead is in WB, or later.
            return f"{where}: the interrupt of clock {pending} was not taken", main, taken, slowest
        elif back is not None and not inside:
            if s.pc != back:
                return f"{where}: the handler returned to {rv.hexa(back)}", main, taken, slowest
            back = None
        if s.trap:
            csr.update(mstatus=MPIE if csr["mstatus"] & MIE else 0, mepc=s.pc)
            known = known - {"mcause", "mtval"} | {"mepc"}
        elif s.insn == MRET:
            csr["mstatus"] = MPIE | (MIE if csr["mstatus"] & MPIE else 0)
        elif s.insn & 0x7f == 0x73 and s.insn >> 12 & 3:
            name, f3, field = CSRS.get(s.insn >> 20), s.insn >> 12 & 7, s.insn >> 15 & 31
            operand = field if f3 & 4 else regs[field]
            old = {"mstatus": MPP | csr["mstatus"], "mip": MEIE if pending is not None else 0, "minstret": retired}.get(name, csr.get(name))
            if name == "mepc" and inside and s.rd:
                csr["mepc"] = stopped = s.value                          # compared with the next pc of the program
                known |= {name}
            elif name and s.rd and (name not in csr or name in known or name in ("mstatus", "mie")) and s.value != old:
                return f"{where}: {name} reads {rv.hexa(s.value)}, not {rv.hexa(old)}", main, taken, slowest
            if name in csr and (f3 & 3 == 1 or field):
                new = operand if f3 & 3 == 1 else (old | operand) if f3 & 3 == 2 else (old & ~operand)
                csr[name] = new & {"mstatus": MIE | MPIE, "mie": MEIE}.get(name, 0xffffffff)
                known |= {name}
                if name == "mepc" and inside and csr[name] != stopped:   # some lines of the program start again
                    first = max((n for n, m in enumerate(main) if m.pc == csr[name]), default=len(main))
                    if [m.pc for m in main[first:]] + [stopped] != list(range(csr[name], stopped + 4, 4)):
                        return f"{where}: mepc was {rv.hexa(stopped)}, but that is not where the program was", main, taken, slowest
                    del main[first:]
        if s.rd:
            regs[s.rd] = s.value
        retired += not s.trap
        if inside:
            if s.trap:
                return f"{where}: a trap in the interrupt handler", main, taken, slowest
            if s.strobe and s.addr == ack:
                pending = None
            inside = s.insn != MRET
            if not inside:
                since, back = s.cycle, csr["mepc"]
        else:
            if (csr["mstatus"] & MIE and csr["mie"] & MEIE) and not enabled:
                since = s.cycle
            # What may differ: the clock, minstret (checked above), and the address and data of what is no load or store.
            counts = s.insn >> 20 == 0xb02 and s.insn & 0x7f == 0x73
            main.append(s._replace(cycle=0, value=0 if counts else s.value, addr=s.addr if s.load or s.strobe else 0,
                                   data=s.data if s.strobe else 0))
    return rv.check_bus(steps), main, taken, slowest


# ---- the sweep ---------------------------------------------------------------------
def directed():
    elf = rv.build_elf([rv.ROOT / "sw/irq.S"], FOLDER / "irq.elf")
    return elf, {n: rv.symbol(elf, n) for n in ("tohost", "handler", "irq_ack", "data", "data_end")}


def sweep(sim, program, waits, seed, stop=False):
    """Returns (the failures as (clock, text), clocks, runs with an interrupt, the longest wait). stop: the first failure
    is enough."""
    elf, at = program
    options = [f"+tohost={at['tohost']:x}", f"+ack={at['irq_ack']:x}", f"+wait={waits}", f"+seed={seed}", "+regs", "+zeroregs",
               f"+from={at['data']:x}", f"+to={at['data_end']:x}"]
    tohost, steps, state = simulate(sim, elf, *options)
    wrong, want, taken, _ = follow(steps, at["handler"], at["irq_ack"])
    if tohost != 1 or wrong or taken or not state:
        return [(-1, f"undisturbed: {wrong or 'no good end'}")], 0, 0, 0
    clocks = steps[-1].cycle

    def one(clock):
        tohost, steps, after = simulate(sim, elf, *options, f"+irq={clock}", max_cycles=2 * clocks + 1000)
        wrong, got, taken, slowest = follow(steps, at["handler"], at["irq_ack"])
        if not wrong and tohost != 1:
            wrong = "the program did not end"
        if not wrong and got != want:
            n = next((n for n, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
            wrong = f"instruction {n} of the program differs: {got[n] if n < len(got) else 'missing'}"
        if not wrong and after != state:
            wrong = "at the end: " + next(f"{a}, undisturbed {b}" for a, b in zip(after, state) if a != b)
        return wrong and (clock, wrong), taken, slowest

    failures, hit, longest = [], 0, 0
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for first in range(0, clocks, 64):
            for wrong, taken, slowest in pool.map(one, range(first, min(first + 64, clocks))):
                failures += [wrong] if wrong else []
                hit, longest = hit + bool(taken), max(longest, slowest)
            if failures and stop:
                break
    return failures, clocks, hit, longest


def run_sweep():
    program, bad = directed(), False
    for load_use in (1, 2):
        sim = rv.build_sim(load_use=load_use, irq=1)
        for waits, seed in WAITS:
            failures, clocks, hit, longest = sweep(sim, program, waits, seed)
            # The line went up behind the last instruction with interrupts on: nothing to take.
            late = clocks - hit
            print(f"LOAD_USE = {load_use}, {f'{waits} % waits' if waits else 'block RAM timing':16} {clocks} runs, one per clock: "
                  f"{clocks - len(failures)} as without the interrupt. It was taken in {hit}, and not in {late} at the end. "
                  f"Longest wait for the handler with interrupts on: {longest} clocks", flush=True)
            for clock, wrong in failures[:3]:
                print(f"  FAIL, clock {clock}: {wrong}")
            bad |= bool(failures) or hit < clocks * 0.9
    return bad


# ---- random programs --------------------------------------------------------------
def make(seed):
    folder = FOLDER / "random"
    folder.mkdir(parents=True, exist_ok=True)
    src = folder / f"r{seed}.S"
    src.write_text(randprog.Interrupted(seed).text)
    elf = rv.build_elf([src], src.with_suffix(".elf"))
    return elf, rv.run_spike(elf), {n: rv.symbol(elf, n) for n in ("tohost", "handler", "irq_ack")}


def wait_percent(seed):
    return (10, 30, 60)[seed % 3]


def judge(sim, seed, program, waits, max_cycles=200000):
    """Returns (what is wrong or None, how many interrupts, how many instructions of the program)."""
    elf, ref, at = program
    gap = (5, 30, 200)[seed % 3]
    tohost, steps, _ = simulate(sim, elf, f"+tohost={at['tohost']:x}", f"+ack={at['irq_ack']:x}", f"+irq={seed % 50}",
                                f"+irqgap={gap}", f"+wait={waits}", f"+seed={seed + 1}", max_cycles=max_cycles)
    wrong, main, taken, _ = follow(steps, at["handler"], at["irq_ack"])
    if not wrong and tohost != 1:
        wrong = "the program did not end"
    return wrong or rv.compare(main, ref), taken, len(main)


def run_random(count):
    bad = 0
    sims = {n: rv.build_sim(load_use=n, irq=1) for n in (1, 2)}
    totals = {(n, w): [0, 0, 0] for n in sims for w in (0, 1)}

    def one(seed):
        program = make(seed)
        found = {(n, w): judge(sims[n], seed, program, w * wait_percent(seed)) for n, w in totals}
        if not any(f[0] for f in found.values()):
            for f in (program[0], program[0].with_suffix(".hex"), program[0].with_suffix(".S")):
                f.unlink()
        return found

    with ThreadPoolExecutor(rv.JOBS) as pool:
        for seed, found in enumerate(pool.map(one, range(count))):
            for key, (wrong, taken, n) in found.items():
                totals[key][0] += not wrong
                totals[key][1] += taken
                totals[key][2] += n
                if wrong:
                    bad += 1
                    print(f"FAIL seed {seed}, LOAD_USE = {key[0]}, waits {key[1]}: {wrong}")
    for (load_use, waits), (good, taken, n) in totals.items():
        print(f"LOAD_USE = {load_use}, {'random waits' if waits else 'block RAM timing':16} {good} of {count} programs match Spike, "
              f"{n} instructions, {taken} interrupts")
        bad += not taken
    return bool(bad)


# ---- planted bugs --------------------------------------------------------------------
def run_bugs():
    program, missed, by = directed(), 0, [0, 0]
    count = 20

    def disturb(sim):                              # as in run_random: every other program without waits
        with ThreadPoolExecutor(rv.JOBS) as pool:
            return [w for w, *_ in pool.map(lambda n: judge(sim, n, programs[n], n % 2 * wait_percent(n), 60000), range(count)) if w]

    with ThreadPoolExecutor(rv.JOBS) as pool:
        programs = list(pool.map(make, range(count)))
    clean = disturb(rv.build_sim(load_use=2, irq=1))
    assert not clean, f"the core without a bug must pass first: {clean}"
    print(f"{'planted bug':50}{'sweep: first clock':22}{'random programs':18}what the sweep says")
    for i, (name, *edits) in enumerate(mutants.IRQ_MUTANTS):
        folder = rv.BUILD / f"irq-mutants/{i}"
        sim = rv.build_sim(mutants.broken(folder, *edits), folder / "sim", load_use=2, irq=1)
        found, when = [], ""
        for waits, seed in WAITS[:2]:
            found = sweep(sim, program, waits, seed, stop=True)[0]
            if found:
                when = f"{found[0][0]}{', waits' if waits else ''}"
                break
        wrong = disturb(sim)
        by[0] += bool(found)
        by[1] += bool(wrong)
        missed += not (found or wrong)
        print(f"{name:50}{when or 'missed':22}{f'{len(wrong)} of {count}':18}{found[0][1][:110] if found else ''}"
              f"{'' if found or wrong else 'MISSED BY BOTH'}", flush=True)
    n = len(mutants.IRQ_MUTANTS)
    print(f"planted interrupt bugs caught: {n - missed} of {n} (sweep {by[0]}, random programs {by[1]})")
    return bool(missed)


# ---- the older tests with IRQ = 1 -------------------------------------------------------
def run_old():
    tests, machine, bad = run_riscv_tests.build_all(), traps.official(), False
    elfs = {n: rv.build_elf([rv.ROOT / f"sw/{n}.S"], FOLDER / f"{n}.elf", flags=["-DMIE_BITS=0x800"]) for n in traps.DIRECTED}
    for load_use in (1, 2):
        sim = rv.build_sim(load_use=load_use, irq=1)
        failed = [*run_riscv_tests.failures(sim, tests), *run_riscv_tests.failures(sim, machine), *run_riscv_tests.failures(sim, machine, waits=40)]
        mine = {n: traps.directed(sim, elf) for n, elf in elfs.items()}
        print(f"IRQ = 1, LOAD_USE = {load_use}, nobody interrupts: {len(tests)} official tests and {len(machine)} for traps, {len(failed)} failed; "
              + ", ".join(f"{n}.S {len(traps.RUNS) - len(m)} of {len(traps.RUNS)} runs" for n, m in mine.items()))
        for problem in (*failed, *((n, *m[0]) for n, m in mine.items() if m)):
            print("  FAIL", problem)
        bad |= bool(failed or any(mine.values()))
    return bad


if __name__ == "__main__":
    what, count = (sys.argv[1:] + ["", "200"])[0], int((sys.argv[2:] + ["200"])[0])
    jobs = {"sweep": run_sweep, "random": lambda: run_random(count), "bugs": run_bugs, "old": run_old}
    if what not in jobs:
        sys.exit(__doc__)
    FOLDER.mkdir(parents=True, exist_ok=True)
    sys.exit(jobs[what]())
