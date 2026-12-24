#!/usr/bin/env python3
"""Traps and CSRs in simulation: the official machine-mode tests (rv32mi) and the
directed tests sw/traps.S, counters.S and access.S, with block RAM timing and with
random waits. Then every one of the 4,096 CSR addresses, on the core and on Spike.

usage: traps.py        both on the core, for every variant of SOC.md
       traps.py bugs   which of the planted trap bugs do the official and the directed tests notice?
The formal check of the same rules is formal/traps.sv.
"""
import sys
from concurrent.futures import ThreadPoolExecutor

import mutants
import run_riscv_tests
import rv

# These three need optional registers that this core does not have, so they cannot pass.
ABSENT = {"breakpoint": "debug triggers", "zicntr": "cycle and instret, the Zicntr extension",
          "pmpaddr": "memory protection"}
DIRECTED = ("traps", "counters", "access")
# Registers that Spike has here and this core may leave out, and why.
OPTIONAL = [
    (range(0x320, 0x321), "mcountinhibit: optional"),
    (range(0x3a0, 0x3f0), "pmpcfg, pmpaddr: memory protection is optional"),
    (range(0x747, 0x748), "mseccfg: only with extensions"), (range(0x757, 0x758), "mseccfgh: only with extensions"),
    (range(0x7a0, 0x7b0), "debug triggers: a separate specification"),
]
RUNS = [(0, 1)] + [(w, s) for w in (10, 40, 70) for s in range(1, 9)]     # (% waits, seed)


def official():
    names = [n for n in run_riscv_tests.names("rv32mi") if n not in ABSENT]
    with ThreadPoolExecutor(rv.JOBS) as pool:
        return dict(zip(names, pool.map(lambda n: run_riscv_tests.build(n, "rv32mi"), names)))


def directed(sim, elf, tag=""):
    """The failures of a directed test as (% waits, seed, number of the case)."""
    def one(run):
        tohost = rv.run_core(sim, elf, tag, trace=False, max_cycles=20000, waits=run[0], seed=run[1])[0]
        return None if tohost == 1 else (*run, rv.verdict(tohost))
    with ThreadPoolExecutor(rv.JOBS) as pool:
        return [r for r in pool.map(one, RUNS) if r]


def every_csr():
    """Read all CSR addresses on the core and on Spike. Which exist on only one?"""
    text = [".globl _start", ".section .text.init", "_start:", "la x30, handler", "csrw mtvec, x30"]
    text += [f".word {n << 20 | 0x22f3:#x}" for n in range(4096)]                # csrrs x5, n, x0
    text += ["la x30, tohost", "li x29, 1", "sw x29, 0(x30)", "1: j 1b", ".align 2",
             "handler: csrr x30, mepc", "addi x30, x30, 4", "csrw mepc, x30", "mret",
             '.section .tohost, "aw", @progbits', ".globl tohost, fromhost", ".align 6",
             "tohost: .dword 0", "fromhost: .dword 0", ""]
    source = rv.BUILD / "every_csr.S"
    source.write_text("\n".join(text))
    elf = rv.build_elf([source], source.with_suffix(".elf"))
    tohost, _, _, steps = rv.run_core(rv.build_sim(), elf)

    def there(finished):
        return {s.insn >> 20 for s in finished if s.insn & 0xfffff == 0x22f3}
    core, spike = there(s for s in steps if not s.trap), there(rv.run_spike(elf))
    known = {n for numbers, _ in OPTIONAL for n in numbers}
    print(f"all 4,096 CSR addresses: {len(core)} exist on the core, {len(spike)} on Spike")
    for numbers, why in OPTIONAL:
        print(f"  only on Spike, {len(spike & set(numbers) - core)} x {why}")
    missing, extra = sorted(spike - core - known), sorted(core - spike)
    for what, found in (("MISSING on the core", missing), ("only on the core", extra)):
        if found:
            print(f"  FAIL {what}: {len(found)}: {' '.join(f'{n:03x}' for n in found)}")
    return tohost != 1 or bool(missing or extra)


def crt0_reports_a_trap():
    """A C program that traps without a handler must end with a fail code, not start again.
    Its first store goes to a serial port, which the test memory does not have."""
    elf = rv.build_elf([rv.ROOT / "sw/crt0.S", rv.ROOT / "sw/soc/early.c"], rv.BUILD / "early.elf", flags=["-O2"])
    tohost = rv.run_core(rv.build_sim(), elf, trace=False, max_cycles=5000)[0]
    print(f"a C program that traps without a handler ends with: {rv.verdict(tohost)}")
    return tohost != 3


def design(tests, elfs):
    failed = every_csr()
    failed |= crt0_reports_a_trap()
    for name, values in (("default", (1, 1, 1, 1)), ("no predictor", (0, 1, 1, 1)), ("ALIGN_ADDER = 0", (1, 1, 0, 1)),
                         ("LOAD_USE = 2", (1, 2, 1, 1)), ("no forwarding", (1, 1, 1, 0))):
        sim = rv.build_sim(None, None, *values)
        bad = [run_riscv_tests.failures(sim, tests, waits=w) for w in (0, 40)]
        mine = {name: directed(sim, elf) for name, elf in elfs.items()}
        failed |= bool(bad[0] or bad[1] or any(mine.values()))
        print(f"{name:16} rv32mi-p: {len(tests) - len(bad[0])} of {len(tests)} passed, with 40 % random waits "
              f"{len(tests) - len(bad[1])} of {len(tests)}; runs passed: "
              + ", ".join(f"{name}.S {len(RUNS) - len(m)} of {len(RUNS)}" for name, m in mine.items()))
        for problem in (*bad[0], *bad[1], *((f"{name}.S", *m[0]) for name, m in mine.items() if m)):
            print("  FAIL", problem)
    print("rv32mi tests left out:", ", ".join(f"{n} ({why})" for n, why in ABSENT.items()))
    return failed


def bugs(tests, elfs):
    missed, by = 0, [0, 0]
    print(f"{'planted bug':48}{'rv32mi':>8}   directed tests")
    for i, (name, *edit) in enumerate(mutants.TRAP_MUTANTS):
        folder = rv.BUILD / f"trap-mutants/{i}"
        sim = rv.build_sim(mutants.broken(folder, *edit), folder / "sim")
        a = set(run_riscv_tests.failures(sim, tests, f".t{i}")) | set(run_riscv_tests.failures(sim, tests, f".t{i}", waits=40))
        a = {x.split()[0] for x in a}
        b = {name: found for name, elf in elfs.items() if (found := directed(sim, elf, f".t{i}"))}
        by[0] += bool(a)
        by[1] += bool(b)
        missed += not (a or b)
        print(f"{name:48}{len(a):>5}/{len(tests)}   " + ("; ".join(f"{name}.S {f[0][2]}, {len(f)} of {len(RUNS)} runs" for name, f in b.items()) or "missed")
              + ("" if a or b else "   MISSED BY BOTH"), flush=True)
    n = len(mutants.TRAP_MUTANTS)
    print(f"planted trap bugs caught: {n - missed} of {n} (rv32mi {by[0]}, directed tests {by[1]})")
    return bool(missed)


if __name__ == "__main__":
    what = {(): design, ("bugs",): bugs}.get(tuple(sys.argv[1:])) or sys.exit(__doc__)
    sys.exit(what(official(), {n: rv.build_elf([rv.ROOT / f"sw/{n}.S"], rv.BUILD / f"{n}.elf") for n in DIRECTED}))
