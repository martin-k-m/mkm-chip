#!/usr/bin/env python3
"""The official riscv-tests for RV32I (rv32ui, physical memory environment).

The test sources, their start-up code and their linker script are used as they
are. ma_data (misaligned loads) also gets sw/misaligned.S, because this core
traps on them and software finishes the job.
"""
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import rv

SUITE = rv.DEPS / "riscv-tests"


def names(suite="rv32ui"):
    """The test list is read from the suite's own makefile."""
    makefrag = SUITE / f"isa/{suite}/Makefrag"
    if not makefrag.exists():
        sys.exit("The official tests are not here. Run `make setup` once first.")
    text = makefrag.read_text()
    block = re.search(rf"{suite}_sc_tests = \\\n(.*?)\n\n", text, re.S)[1]
    return block.replace("\\", " ").split()


def build(name, suite="rv32ui"):
    sources = [SUITE / f"isa/{suite}/{name}.S"]
    if name == "ma_data":
        sources.append(rv.ROOT / "sw/misaligned.S")
    return rv.build_elf(sources, rv.BUILD / f"riscv-tests/{name}.elf",
                        script=SUITE / "env/p/link.ld",
                        flags=["-I", SUITE / "env/p", "-I", SUITE / "isa/macros/scalar"])


def failures(sim, elfs, tag="", cov=None, waits=0):
    """Names of the tests that do not report a pass (tohost = 1)."""
    def one(name):
        tohost, _, c, _ = rv.run_core(sim, elfs[name], tag, trace=False, max_cycles=20000 if not waits else 200000,
                                      waits=waits, seed=len(name))
        return name, tohost, c
    bad = []
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for name, tohost, c in pool.map(one, elfs):
            if tohost != 1:
                bad.append(f"{name} ({rv.verdict(tohost)})")
            if cov is not None:
                rv.add_coverage(cov, c)
    return bad


def build_all():
    with ThreadPoolExecutor(rv.JOBS) as pool:
        return dict(zip(names(), pool.map(build, names())))


if __name__ == "__main__":
    elfs = build_all()
    failed = False
    for predict, load_use, adder, forward in ((1, 1, 1, 1), (0, 1, 1, 1), (1, 1, 0, 1), (1, 2, 1, 1), (1, 1, 1, 0)):
        sim = rv.build_sim(None, None, predict, load_use, adder, forward)       # see SOC.md
        for waits in (0, 40):
            bad = failures(sim, elfs, waits=waits)
            failed = failed or bool(bad)
            for b in bad:
                print("FAIL", b)
            print(f"riscv-tests rv32ui-p, PREDICT = {predict}, LOAD_USE = {load_use}, ALIGN_ADDER = {adder}, FORWARD = {forward}, {waits:2} % random waits: "
                  f"{len(elfs) - len(bad)} of {len(elfs)} passed")
    sys.exit(failed or len(elfs) < 40)
