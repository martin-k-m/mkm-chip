#!/usr/bin/env python3
"""Checks the core with riscv-formal: a solver searches for a broken instruction.

Each check asks: is there any program, any memory answer and any register content
for which the instruction that finishes in clock N breaks the rule? It is asked for
every N from the first instruction to the last clock below. "no counterexample" says nothing about
later clocks: it is a bounded search, not a proof.

usage: formal.py design    every check on the real core, which must pass. The memories
                           refuse requests and answer late as the solver likes
       formal.py ram       the same with block RAM timing only, for more clocks
       formal.py traps     the rules for traps and CSRs in formal/traps.sv, with waits
       formal.py traps-ram the same with block RAM timing
       formal.py bugs      planted bugs: at which clock does the named check
                           find the first counterexample?
       formal.py trap-bugs the same for the trap and CSR rules
       formal.py irq-bugs  the same for the interrupt, needs IRQ=1
IRQ=1 in the environment runs any of these on the core with an interrupt line that does what
the solver likes, and adds the rules for it.
LOAD_USE=2 in the environment runs any of these on the core as the computer with CAN
uses it: a loaded value goes to the register file first.
Needs sby, yosys and a solver on the PATH (.github/workflows/riscv-formal.yml).
"""
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import mutants
import rv

URL = "https://github.com/YosysHQ/riscv-formal"
COMMIT = "c992aa61fdfe0846c5ed90324c596202a1c69b76"
HOME = rv.DEPS / "riscv-formal"
FIRST = 5                # clocks to check. Clock 0 is the reset, 5 the first finish
LAST = {"design": 15, "ram": 25}
SHORTER = {("reg_ch0", "design"): 14, ("reg_ch0", "ram"): 18, ("cover", "ram"): 15,
           ("csr_minstret", "design"): 12, ("csr_minstret", "ram"): 20,    # 64-bit sums are hard for the solver
           ("csr_mcycle", "design"): 10, ("csr_mcycle", "ram"): 17}        # slow ones
LIMIT = 900              # seconds for one solver run
CORE = mutants.CORE
LOAD_USE = int(os.environ.get("LOAD_USE", "1"))
IRQ = int(os.environ.get("IRQ", "0"))
if LOAD_USE not in (1, 2) or IRQ not in (0, 1):
    sys.exit("formal: LOAD_USE is 1 or 2, IRQ is 0 or 1")
LIVE = 6 if IRQ else 3   # clocks from one finished instruction to the next, at most
# Every check that has to run. genchecks.py leaves one out silently if checks.cfg does.
EXPECTED = {f"insn_{i}_ch0" for i in """add addi and andi auipc beq bge bgeu blt bltu bne jal jalr
    lb lbu lh lhu lui lw or ori sb sh sll slli slt slti sltiu sltu sra srai srl srli sub sw xor xori""".split()} | {
    "reg_ch0", "pc_fwd_ch0", "pc_bwd_ch0", "causal_ch0", "unique_ch0", "liveness_ch0", "ill_ch0",
    "bus_imem_ch0", "bus_dmem_ch0", "cover"}

def csr(*numbers):
    return "CSR_READ " + " || ".join(f"insn[31:20] == 12'h{n}" for n in numbers)


# Our own checks: formal/traps.sv with one rule switched on.
TRAPS = {
    "trap_when": "TRAP_WHEN", "trap_next": "TRAP_NEXT", "trap_quiet": "TRAP_QUIET",
    "csr_mstatus": csr("300"), "csr_mtvec": csr("305"), "csr_mscratch": csr("340"), "csr_mepc": csr("341"),
    "csr_mcause": csr("342"), "csr_mtval": csr("343"),
    "csr_minstret": csr("B02", "B82"), "csr_mcycle": "MCYCLE", "csr_fixed": "CSR_READ csr_fixed"}
if IRQ:
    TRAPS |= {"irq_when": "IRQ_WHEN", "csr_mie": csr("304"), "csr_mip": "MIP"}

# Bugs that the simulation list in mutants.py does not have.
EXTRA = [
    ("a stalled instruction runs twice", CORE, "id_valid && !stall && !redirect;",
     "id_valid && !redirect;"),
    ("kept instruction is overwritten", CORE, "if (!kept)    kept_insn <=", "kept_insn <="),
    ("stall does not look at ex_valid", CORE, "wire stall_ex   = ex_valid && ex_load", "wire stall_ex   = ex_load"),
    ("trapped store still writes memory", CORE, "ex_valid && !trap && ex_store", "ex_valid && ex_store"),
    ("every trap writes memory", CORE, "ex_valid && !trap && ex_store", "ex_valid && (trap || ex_store)"),
    ("opcode 0 is not illegal", mutants.DEC, "default: illegal = 1;\n        endcase\n    end",
     "7'b0000000: ;\n            default: illegal = 1;\n        endcase\n    end"),
    ("no wait while the load is in MEM", CORE, "wire stall_mem  = (LOAD_USE == 2) &&", "wire stall_mem  = 1'b0 &&"),
]
EDITS = {name: [edit] for name, *edit in mutants.MUTANTS + EXTRA + mutants.TRAP_MUTANTS}
EDITS |= {name: edits for name, *edits in mutants.IRQ_MUTANTS}

# (planted bug, the check that looks at it, is a counterexample expected)
BUGS = [
    ("no forwarding from MEM to rs1", "reg", True),
    ("no forwarding from WB to rs2", "reg", True),
    ("WB wins over MEM (older value)", "reg", True),
    ("no register file bypass for rs2", "reg", True),
    ("no load-use stall", "reg", True),
    ("load-use stall ignores rs2", "reg", True),
    ("trapped load still writes rd", "reg", True),
    ("x0 is forwarded from MEM", "insn_add", True),
    ("jump does not flush ID", "pc_fwd", True),
    ("jump does not flush IF", "pc_fwd", True),
    ("stall beats a trap", "pc_fwd", True),
    ("a stalled instruction runs twice", "pc_fwd", True),
    ("predictor: not-taken guess is never checked", "insn_beq", True),
    ("predictor: a non-jump is never checked", "insn_addi", True),
    ("branch compares the old rs2", "insn_blt", True),
    ("branch offset is not sign-extended", "insn_bne", True),
    ("JALR keeps bit 0 of the target", "insn_jalr", True),
    ("LB is not sign-extended", "insn_lb", True),
    ("SH always writes the low half", "insn_sh", True),
    ("SRA shifts in zeros", "insn_sra", True),
    ("opcode 0 is not illegal", "ill", True),
    ("every trap writes memory", "ill", True),
    ("kept instruction is overwritten", "bus_imem", True),
    ("trapped store still writes memory", "bus_dmem", True),
    ("stall does not look at ex_valid", "liveness", True),
    ("misaligned check drops the carry", "insn_lw", True),
    ("jump forgets a fetch that is still owed", "pc_fwd", True),
    ("pc moves on when the fetch was refused", "pc_fwd", True),
    ("second fetch while one is owed", "bus_imem", True),
    ("no fetch in the clock of an answer", "liveness", True),
    ("fetch goes on while ID is full", "bus_imem", True),
    ("instruction is lost while ID waits", "pc_fwd", True),
    ("kept instruction survives a jump", "pc_fwd", True),
    ("load does not wait for its answer", "insn_lw", True),
    ("refused request counts as taken", "bus_dmem", True),
    ("access behind a late load is made twice", "bus_dmem", True),
    ("loaded value is lost while MEM waits", "insn_lw", True),
    ("EX acts again in every clock of a wait", "pc_fwd", True),
    # Outside what these checks can see. pc_bwd waits for a younger instruction that
    # finishes before an older one, which cannot happen in this pipeline.
    ("FENCE.I does not flush", "pc_fwd", False),
    ("stall after every load", "liveness", False),
    ("jump does not flush IF", "pc_bwd", False),
]
# Changes nothing at LOAD_USE = 1. A counterexample shows that the checks really run the other core.
if LOAD_USE == 2:
    BUGS.append(("no wait while the load is in MEM", "reg", True))
    # pc_fwd cannot see this one here: EX takes no value straight from memory, so it decides the
    # same in every clock of a wait and the order of finished instructions does not change.
    # It still writes CSRs again and again, and csr_mscratch in trap-bugs finds that.
    BUGS[BUGS.index(("EX acts again in every clock of a wait", "pc_fwd", True))] = (
        "EX acts again in every clock of a wait", "pc_fwd", False)

TRAP_BUGS = [(name, check, True) for name, check in (
    ("mepc is the pc after the trap", "csr_mepc"),
    ("trap does not save mepc", "csr_mepc"),
    ("ECALL reports cause 8 (user mode)", "csr_mcause"),
    ("misaligned store reports a load", "csr_mcause"),
    ("mtval of an illegal instruction is 0", "csr_mtval"),
    ("mtval of a misaligned jump is the pc", "csr_mtval"),
    ("trap leaves MIE on", "csr_mstatus"),
    ("MRET does not restore MIE", "csr_mstatus"),
    ("MRET goes to mtvec", "trap_next"),
    ("trap goes to mepc", "trap_next"),
    ("misaligned jump does not trap", "trap_when"),
    ("branch traps although it is not taken", "trap_when"),
    ("unknown CSR reads 0 and does not trap", "trap_when"),
    ("write to a read-only CSR does not trap", "trap_when"),
    ("64-bit store is not illegal", "trap_when"),
    ("CSRRC sets the bits", "csr_mscratch"),
    ("CSRRWI takes the register, not the number", "csr_mscratch"),
    ("mepc keeps its low two bits", "csr_mepc"),
    ("mtvec keeps its low two bits", "csr_mtvec"),
    ("mstatus.MPP reads 0", "csr_mstatus"),
    ("misa claims a multiplier", "csr_fixed"),
    ("trap is lost during a load-use stall", "trap_when"),
    ("trap saves its state in every clock of a wait", "csr_mstatus"),
    ("trapped load still writes rd", "trap_quiet"),
    ("CSRRS with x0 counts as a write", "trap_when"),
    ("EX acts again in every clock of a wait", "csr_mscratch"),
    ("load or store outside memory does not trap", "trap_when"),
    ("only the store traps outside memory", "trap_when"),
    ("RAM seems twice as big", "trap_when"),
    ("fetch outside memory does not trap", "trap_when"),
    ("store access fault reports a load", "csr_mcause"),
    ("mtval of a fetch fault is the word", "csr_mtval"),
    ("a word from outside memory reports as illegal", "csr_mcause"),
    ("mstatush does not exist", "trap_when"),
    ("the last event counter does not exist", "trap_when"),
    ("address 0xB01 exists", "trap_when"),
    ("minstret counts a trapped instruction", "csr_minstret"),
    ("minstret counts in every clock of a wait", "csr_minstret"),
    ("minstret has 32 bits", "csr_minstret"),
    ("a write to minstreth is lost", "csr_minstret"),
    ("mcycle has 32 bits", "csr_mcycle"),
    ("mcycle counts instructions", "csr_mcycle"),
)] + [("load or store outside memory does not trap", "bus_dmem", True)]


IRQ_BUGS = [(name, check, True) for name, check in (
    ("mepc is the pc behind the interrupted one", "csr_mepc"),
    ("the interrupted store still goes out", "bus_dmem"),
    ("the interrupted load still goes out", "bus_dmem"),
    ("the interrupted instruction still writes rd", "reg"),
    ("the interrupted CSR write still happens", "csr_mscratch"),
    ("the interrupted write to minstret or mie happens", "csr_minstret"),
    ("a jump wins over the interrupt", "irq_when"),
    ("an MRET wins over the interrupt: the pc", "irq_when"),
    ("an MRET wins over the interrupt: the CSRs", "csr_mstatus"),
    ("the instruction behind the interrupted one runs", "irq_when"),
    ("mstatus.MIE is ignored", "irq_when"),
    ("mie.MEIE is ignored", "irq_when"),
    ("switching interrupts off works one clock late", "irq_when"),
    ("an interrupt acts in every clock of a wait", "csr_mstatus"),
    ("mcause has no interrupt bit", "csr_mcause"),
    ("mcause comes from the interrupted instruction", "csr_mcause"),
    ("mtval comes from the interrupted instruction", "csr_mtval"),
    ("the interrupted instruction counts as retired", "csr_minstret"),
    ("an interrupt leaves interrupts on", "csr_mstatus"),
)]
# These two need to know when the line was up, so they are looked for with block RAM timing.
IRQ_BUGS_RAM = [("an interrupt has to wait for a load-use stall", "irq_when", True), ("mip does not show the interrupt", "csr_mip", True)]


def fetch():
    if not (HOME / ".git").exists():
        rv.run(["git", "init", "-q", HOME])
        rv.run(["git", "-C", HOME, "remote", "add", "origin", URL])
    rv.run(["git", "-C", HOME, "fetch", "-q", "--depth", "1", "origin", COMMIT])
    rv.run(["git", "-C", HOME, "checkout", "-q", COMMIT])


def generate(name, clock, mode, edits=()):
    """Put the core (with one bug, given as its edits, if asked) in riscv-formal and write the checks for one clock."""
    folder = HOME / "cores" / f"{name}_{mode}_clock{clock}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    for src in rv.RTL:
        text = src.read_text()
        for file, old, new in edits:
            if src.name == file:
                assert text.count(old) == 1, f"{name}: the text to change must appear once"
                text = text.replace(old, new)
        (folder / src.name).write_text(text)
    shutil.copy(rv.ROOT / "formal/wrapper.sv", folder)
    shutil.copy(rv.ROOT / "formal/map.sv", folder)
    config = (rv.ROOT / "formal/checks.cfg").read_text()
    config = re.sub(r"\bL N$", f"{clock - LIVE} N", config, flags=re.M)
    config = re.sub(r"\bN$", str(clock), re.sub(r"\bT N$", f"{clock - 3} N", config, flags=re.M), flags=re.M)
    if mode == "ram":
        config = config.replace("[defines]\n", "[defines]\n`define BLOCK_RAM_TIMING\n")
    if LOAD_USE == 2:
        assert "[defines]\n" in config
        config = config.replace("[defines]\n", "[defines]\n`define LOAD_USE_2\n")
    if IRQ:
        config = config.replace("[defines]\n", "[defines]\n`define IRQ\n`define RISCV_FORMAL_CSR_MIP\n")
    (folder / "checks.cfg").write_text(config)
    rv.run([sys.executable, "../../checks/genchecks.py"], cwd=folder)
    # genchecks.py knows only its own checks. `causal` has the frame that ours need.
    shutil.copy(rv.ROOT / "formal/traps.sv", folder / "rvfi_traps_check.sv")
    frame = (folder / "checks/causal_ch0.sby").read_text()
    assert frame.count("/checks/rvfi_causal_check.sv") == 1
    frame = frame.replace("/checks/rvfi_causal_check.sv", f"/cores/{folder.name}/rvfi_traps_check.sv")
    for check, rule in TRAPS.items():
        text = frame.replace("rvfi_causal_check", "rvfi_traps_check").replace("causal_ch0", check)
        text = text.replace("`define RISCV_FORMAL\n", f"`define RISCV_FORMAL\n`define {rule}\n")
        assert f"`define {rule}\n" in text
        (folder / "checks" / f"{check}.sby").write_text(text)
    return folder / "checks"


def solve(folder, check, clock):
    """Returns (PASS, FAIL or what else happened, seconds, the log)."""
    start = time.time()
    p = subprocess.run(["timeout", str(LIMIT), "sby", "-f", f"{check}.sby"], cwd=folder,
                       capture_output=True, text=True)
    log, status = p.stdout + p.stderr, folder / check / "status"
    word = "TIMEOUT" if p.returncode == 124 else status.read_text().split()[0] if status.exists() else "ERROR"
    # A pass counts only if the solver really looked at that clock.
    if word == "PASS" and check != "cover" and f"Checking assertions in step {clock}.." not in log:
        word = "NOT CHECKED"
    return word, time.time() - start, log


def clocks(check, mode):
    """The clocks to look at. liveness and unique need an instruction some clocks before."""
    last = SHORTER.get((check, mode), LAST[mode])
    first = last if check == "cover" else FIRST + (LIVE if check.startswith("liveness") else 3 * check.startswith("unique"))
    return range(first, last + 1)


def design(mode, traps=False):
    folders = {n: generate("rv32_core", n, mode) for n in range(FIRST, LAST[mode] + 1)}
    checks = sorted((p.stem for p in folders[LAST[mode]].glob("*.sby") if (p.stem in TRAPS) == traps), key=lambda c: (c != "reg_ch0", c.startswith("insn_"), c))
    expected = set(TRAPS) if traps else EXPECTED
    if set(checks) != expected:
        sys.exit(f"formal: the list of checks is wrong, missing or extra: {sorted(expected ^ set(checks))}")
    runs = bad = 0
    with ThreadPoolExecutor(rv.JOBS) as pool:
        jobs = {c: {n: pool.submit(solve, folders[n], c, n) for n in clocks(c, mode)} for c in checks}
        for check in checks:
            mine = {n: job.result() for n, job in jobs[check].items()}
            wrong = {n: r for n, r in mine.items() if r[0] != "PASS"}
            runs += len(mine)
            bad += bool(wrong)
            verdict = ("every case reached" if check == "cover" else "no counterexample") if not wrong else (
                ", ".join(f"{r[0]} at {n}" for n, r in wrong.items()))
            print(f"{check.removesuffix('_ch0'):12} clocks {min(mine):2} to {max(mine)}   {verdict:20}"
                  f"{sum(r[1] for r in mine.values()):6.0f} s, the last clock {mine[max(mine)][1]:4.0f} s", flush=True)
            if wrong:
                print(next(iter(wrong.values()))[2][-3000:], flush=True)
    insns = sum(c.startswith("insn_") for c in checks)
    what = "traps and CSRs" if traps else f"{insns} instructions, {len(checks) - insns} others"
    print(f"formal, LOAD_USE = {LOAD_USE}, IRQ = {IRQ}, {'block RAM timing' if mode == 'ram' else 'memories that wait'}: "
          f"{len(checks) - bad} of {len(checks)} checks pass ({what}), {runs} solver runs. Bounded: nothing is said about later clocks")
    return not bad


def bugs(planted, mode="design"):
    def job(item):
        """Tries one clock after the other until there is a counterexample."""
        number, (name, short, _) = item
        check, seconds = short if short in TRAPS else f"{short}_ch0", 0
        for clock in clocks(check, mode):
            word, took, log = solve(generate(f"bug{number}", clock, mode, EDITS[name]), check, clock)
            seconds += took
            if word != "PASS":
                break
        return word, clock, seconds, log

    good = found = 0
    print(f"{'planted bug':46}{'check':14}result")
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for (name, check, want), (word, clock, seconds, log) in zip(planted, pool.map(job, enumerate(planted))):
            ok = word == ("FAIL" if want else "PASS")
            good += ok
            found += word == "FAIL"
            verdict = {"PASS": f"nothing found up to clock {clock}",
                       "FAIL": f"counterexample at clock {clock}"}.get(word, word)
            print(f"{name:46}{check:14}{verdict:32}{seconds:4.0f} s{'' if ok else '  UNEXPECTED'}", flush=True)
            if word not in ("PASS", "FAIL"):
                print(log[-3000:], flush=True)
    wanted = sum(want for *_, want in planted)
    print(f"formal: a counterexample for {found} of {wanted} planted bugs that these checks should see. "
          f"In {len(planted) - wanted} more runs the bug is outside what the check can see")
    return good == len(planted)


if __name__ == "__main__":
    jobs = {"design": lambda: design("design"), "ram": lambda: design("ram"), "bugs": lambda: bugs(BUGS),
            "traps": lambda: design("design", True), "traps-ram": lambda: design("ram", True), "trap-bugs": lambda: bugs(TRAP_BUGS),
            "irq-bugs": lambda: all([bugs(IRQ_BUGS), bugs(IRQ_BUGS_RAM, "ram")])}
    if len(sys.argv) != 2 or sys.argv[1] not in jobs:
        sys.exit(__doc__)
    if sys.argv[1] == "irq-bugs" and not IRQ:
        sys.exit("formal: irq-bugs needs IRQ=1")
    missing = [tool for tool in ("sby", "yosys", "bitwuzla") if not shutil.which(tool)]
    if missing:
        sys.exit(f"formal: not on PATH: {', '.join(missing)}. See riscv/README.md, Run it")
    fetch()
    sys.exit(not jobs[sys.argv[1]]())
