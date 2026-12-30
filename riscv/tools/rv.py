"""Shared helpers: build a program, run it on the core and on Spike, compare.

Outside tools come from DEPS (default: riscv/deps, filled by tools/setup.sh).
Everything that is written goes to riscv/build.
"""
import os
import re
import subprocess
import threading
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPS = Path(os.environ.get("DEPS", ROOT / "deps")).resolve()
BUILD = ROOT / "build"
GCC = DEPS / "gcc/bin/riscv-none-elf-"
SPIKE = DEPS / "spike"
JOBS = int(os.environ.get("JOBS", "4"))

RTL = sorted((ROOT / "rtl").glob("*.v"))
TB = [ROOT / "tb/tb_core.v", ROOT / "tb/coverage.v"]
MARCH = ["-march=rv32i_zicsr_zifencei", "-mabi=ilp32", "-mno-relax"]
BASE, SIZE = 0x80000000, 0x20000

# One finished instruction on the core.
Step = namedtuple("Step", "cycle pc insn trap rd value load strobe addr data")


def run(cmd, **kw):
    """Run a command, stop with its output if it fails."""
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, **kw)
    if p.returncode:
        raise SystemExit(f"{' '.join(map(str, cmd))}\n{p.stdout}{p.stderr}")
    return p.stdout


LOAD_USE = 1                                      # the default in rtl/rv32_core.v


def build_sim(rtl=None, out=None, predict=True, load_use=LOAD_USE, align_adder=1, forward=1, irq=0):
    """Compile the core and the testbench with Icarus Verilog."""
    BUILD.mkdir(exist_ok=True)
    out = out or BUILD / f"sim{int(predict)}{load_use}{align_adder}{forward}{irq}"
    run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", "-DTRACE", f"-Ptb_core.PREDICT={int(predict)}",
         f"-Ptb_core.LOAD_USE={load_use}", f"-Ptb_core.ALIGN_ADDER={align_adder}",
         f"-Ptb_core.FORWARD={forward}", f"-Ptb_core.IRQ={irq}", "-o", out,
         *(rtl or RTL), *TB])
    return out


def build_elf(sources, out, script=ROOT / "sw/link.ld", flags=()):
    """Assemble or compile and link. Returns the ELF path; writes .hex beside it."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    run([f"{GCC}gcc", *MARCH, "-static", "-nostdlib", "-nostartfiles", "-ffreestanding",
         "-Wl,--no-warn-rwx-segments", "-T", script, *flags, *sources, "-o", out])
    raw = out.with_suffix(".bin")
    run([f"{GCC}objcopy", "-O", "binary", out, raw])
    data = raw.read_bytes()
    raw.unlink()
    assert len(data) <= SIZE, f"{out} is too big for the test memory"
    data += b"\0" * (-len(data) % 4)
    words = (int.from_bytes(data[i:i + 4], "little") for i in range(0, len(data), 4))
    out.with_suffix(".hex").write_text("".join(f"{w:08x}\n" for w in words))
    return out


def symbol(elf, name):
    for line in run([f"{GCC}nm", elf]).splitlines():
        addr, _, sym = line.split()[-3:] if len(line.split()) == 3 else (None, None, None)
        if sym == name:
            return int(addr, 16)
    raise SystemExit(f"{elf}: no symbol {name}")


OUTSIDE = -1                                      # instead of tohost, see verdict()


def verdict(tohost):
    """In words, why a run did not end with a pass."""
    return "no end" if tohost is None else "an access outside RAM" if tohost == OUTSIDE else f"case {tohost >> 1}"


def run_core(sim, elf, tag="", trace=True, max_cycles=200000, waits=0, seed=1, extra=()):
    """Run on the RTL. Returns (tohost, OUTSIDE or None, cycles, coverage, steps or None).
    waits = 0: block RAM timing. waits = n: n % random waits on both ports.
    extra: more plusargs of tb/tb_core.v."""
    elf = Path(elf)
    trace_file = elf.with_name(f"{elf.name}{tag}.trace")
    cmd = ["vvp", "-n", sim, f"+hex={elf.with_suffix('.hex')}",
           f"+tohost={symbol(elf, 'tohost'):08x}", f"+max={max_cycles}",
           f"+wait={waits}", f"+seed={seed}", *extra]
    if trace:
        cmd.append(f"+trace={trace_file}")
    out = run(cmd)
    done = re.search(r"DONE tohost=(\S+) cycles=(\d+)", out)
    cov = {m[2]: (m[1], int(m[3])) for m in re.finditer(r"^(COV|NEVER) (\S+) (\d+)", out, re.M)}
    steps = None
    if trace:
        with open(trace_file) as lines:
            steps = read_trace(lines)
        trace_file.unlink()
    if not done:
        return OUTSIDE if "OUTSIDE" in out else None, None, cov, steps
    tohost = int(done[1], 16) if re.fullmatch("[0-9a-f]+", done[1]) else None
    return tohost, int(done[2]), cov, steps


class Steps(list):
    """The finished instructions, in .bus every request the data memory took, and in .irqs the clocks
    in which the interrupt line went up."""
    def __init__(self):
        super().__init__()
        self.bus, self.irqs = [], []


def check_bus(steps):
    """The memory must see each load and store once, in order, and nothing else.
    A load that is asked twice gives the right value from RAM, but it loses a
    byte on a serial port. None, or a text about the first difference."""
    want = [(s.addr, s.strobe, s.data if s.strobe else None) for s in steps if s.load or s.strobe]
    seen = [(a, w, d if w else None) for a, w, d in steps.bus]
    for n, (a, b) in enumerate(zip(want, seen)):
        if a != b:
            return f"memory access {n}: the memory saw {b}, the instruction was {a}"
    # The run stops at the last store. One younger access may be on its way.
    if not 0 <= len(seen) - len(want) <= 1:
        return f"the memory saw {len(seen)} accesses, the instructions made {len(want)}"
    return None


def read_trace(lines):
    """Lines the core wrote. An unknown (x) bit becomes None, which never matches."""
    def num(s):
        return int(s, 16) if re.fullmatch("[0-9a-f]+", s) else None
    steps = Steps()
    for line in lines:
        f = line.split()
        if f[0] == "RESET":                       # what happened before does not count
            steps = Steps()
            continue
        if f[0] == "BUS":
            steps.bus.append((num(f[1]), num(f[2]), num(f[3])))
            continue
        if f[0] == "IRQ":
            steps.irqs.append(int(f[1]))
            continue
        steps.append(Step(int(f[0]), num(f[1]), num(f[2]), f[3] == "1",
                          int(f[5]) if f[4] == "1" else 0, num(f[6]) if f[4] == "1" else 0,
                          f[7] == "1", num(f[8]), num(f[9]), num(f[10])))
    return steps


# ---- the reference: Spike --------------------------------------------------
# A commit line of Spike looks like
#   core   0: 3 0x80000010 (0x00a12023) x5  0x00000001 mem 0x80000100 0x0000002a
COMMIT = re.compile(r"core\s+0: \d 0x([0-9a-f]+) \(0x([0-9a-f]+)\)(.*)")
REG = re.compile(r" x(\d+)\s+0x([0-9a-f]+)")
MEM = re.compile(r" mem 0x([0-9a-f]+)(?: 0x([0-9a-f]+))?")

RefStep = namedtuple("RefStep", "pc insn rd value addr data")


def run_spike(elf, limit=None):
    """Run on Spike. Returns the instructions it committed, from _start on.
    limit: for a program that may never end, stop Spike after so many of them.
    Spike's own --instructions cannot do this: every trap uses up thousands of it."""
    log = Path(f"{elf}.spike")
    env = dict(os.environ, PATH=f"{DEPS / 'dtc/usr/bin'}:{os.environ['PATH']}")
    cmd = [str(SPIKE), "--isa=rv32i_zicsr_zifencei", "--priv=m", f"-m{BASE:#x}:{SIZE:#x}", "--log-commits"]
    if not limit:
        subprocess.run([*cmd, f"--log={log}", str(elf)],
                       check=True, stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=120)
        with open(log) as lines:
            steps = read_commits(lines)
        log.unlink()
        return steps
    # Without --log the same lines go to stderr, so they can be counted as they come.
    with subprocess.Popen([*cmd, str(elf)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True, errors="replace", env=env) as p:
        timer = threading.Timer(30, p.kill)       # a loop of traps commits nothing
        timer.start()
        steps = read_commits(p.stderr, limit)
        p.kill()
        timer.cancel()
    return steps


def read_commits(lines, limit=None):
    steps, started = [], False
    for line in lines:
        m = COMMIT.match(line)
        if not m:
            continue
        pc = int(m[1], 16)
        started = started or pc == BASE           # skip Spike's own boot code
        if not started:
            continue
        reg, mem = REG.search(m[3]), MEM.search(m[3])
        steps.append(RefStep(pc, int(m[2], 16),
                             int(reg[1]) if reg else 0, int(reg[2], 16) if reg else 0,
                             int(mem[1], 16) if mem else None,
                             int(mem[2], 16) if mem and mem[2] else None))
        if len(steps) == limit:
            break
    return steps


def difference(steps, ref):
    """Instruction by instruction. Returns None, or the first difference: its number
    among the instructions that did not trap, what differs, and a text."""
    done = [s for s in steps if not s.trap]       # Spike does not commit a trapping instruction
    for n, s in enumerate(done):
        if n >= len(ref):
            return n, "end", f"instruction {n}: the core went on after Spike stopped"
        r = ref[n]
        where = f"instruction {n} at pc {r.pc:08x} ({r.insn:08x})"
        if (s.pc, s.insn) != (r.pc, r.insn):
            return n, "pc", f"{where}: the core finished pc {hexa(s.pc)} ({hexa(s.insn)}) instead"
        if (s.rd, s.value) != (r.rd, r.value):
            return n, "register", f"{where}: x{s.rd} = {hexa(s.value)}, Spike has x{r.rd} = {r.value:08x}"
        if s.load or s.strobe:
            if s.addr != r.addr:
                return n, "address", f"{where}: address {hexa(s.addr)}, Spike has {hexa(r.addr)}"
        elif r.addr is not None:
            return n, "access", f"{where}: no memory access, Spike has one"
        if s.strobe:
            size = 1 << (s.insn >> 12 & 3)
            mask = (1 << 8 * size) - 1
            lanes = ((1 << size) - 1) << (s.addr & 3)
            if s.strobe != lanes or s.data is None or r.data is None:
                return n, "lanes", f"{where}: byte lanes {s.strobe:04b}, expected {lanes:04b}"
            if s.data >> 8 * (s.addr & 3) & mask != r.data & mask:
                return n, "stored", f"{where}: stored {hexa(s.data)}, Spike stored {r.data:x}"
        elif r.data is not None:
            return n, "access", f"{where}: no store, Spike has one"
    return None


def compare(steps, ref):
    """None, or a text about the first difference."""
    found = difference(steps, ref)
    return found and found[2]


def hexa(v):
    return "unknown" if v is None else f"{v:08x}"


# ---- the timing rule -------------------------------------------------------
def reads(insn):
    """Registers an instruction really reads, from the ISA manual's formats."""
    op, f3 = insn & 0x7f, insn >> 12 & 7
    rs1, rs2 = insn >> 15 & 31, insn >> 20 & 31
    if op in (0x33, 0x63, 0x23):                  # register-register, branch, store
        return {rs1, rs2}
    if op in (0x13, 0x03, 0x67) or (op == 0x73 and f3 in (1, 2, 3)):
        return {rs1}
    return set()


BTB_ENTRIES = 16                                  # 2**BTB_BITS in rtl/rv32_core.v


def jump_taken(insn, pc, next_pc, regs):
    """Did this jump or branch go to its target? Decided from the ISA rules."""
    if insn & 0x7f != 0x63:
        return True                               # JAL, JALR
    f3 = insn >> 12 & 7
    a, b = regs[insn >> 15 & 31], regs[insn >> 20 & 31]
    if f3 in (4, 5):                              # signed compare
        a, b = a ^ 0x80000000, b ^ 0x80000000
    less = a == b if f3 < 2 else a < b
    return less != bool(f3 & 1)


class Predictor:
    """A second implementation of the branch target buffer, written from its
    description. An entry is [pc, target, counter]."""

    def __init__(self):
        self.table = {}

    def lookup(self, pc):
        e = self.table.get(pc // 4 % BTB_ENTRIES)
        return e[1] if e and e[0] == pc and e[2] >= 2 else (pc + 4) & 0xffffffff

    def resolve(self, step, guess, next_pc, regs):
        index, e = step.pc // 4 % BTB_ENTRIES, self.table.get(step.pc // 4 % BTB_ENTRIES)
        if step.insn & 0x7f not in (0x63, 0x6f, 0x67):
            if guess != (step.pc + 4) & 0xffffffff:
                self.table.pop(index, None)       # a guess for something that is no jump
            return
        if step.trap:
            return
        taken = jump_taken(step.insn, step.pc, next_pc, regs)
        if e and e[0] == step.pc:
            e[2] = min(e[2] + 1, 3) if taken else max(e[2] - 1, 0)
            if taken:
                e[1] = next_pc
        elif taken:
            self.table[index] = [step.pc, next_pc, 2]


def timing(steps, predict=True, load_use=LOAD_USE, forward=1):
    """Replay the finished instructions against a model of the pipeline and the
    predictor. Returns (lost clocks as a list of (load-use, flush), None or the
    first place where the core's clock count differs from the model's).
    It holds without waits: memory that is always ready and answers in the next clock."""
    lost, waiting, regs, btb = [], [], [0] * 32, Predictor()
    if not steps:
        return lost, "nothing finished"
    ready = {}                                    # register: first clock a reader can finish
    clock, stall = steps[0].cycle, 0              # the model's clock in WB
    for prev, cur in zip(steps, steps[1:]):
        if None in (prev.pc, prev.insn, cur.pc, cur.insn):
            return lost, "unknown (x) in the trace"
        # prev was fetched 4 clocks before WB, more if it had to wait in ID. The
        # predictor then knows everything that left EX (WB - 2) before that.
        fetched = clock - 4 - stall
        while waiting and waiting[0][0] - 2 < fetched:
            btb.resolve(*waiting.pop(0)[1:])
        guess = btb.lookup(prev.pc) if predict else (prev.pc + 4) & 0xffffffff
        if predict:
            waiting.append((clock, prev, guess, cur.pc, list(regs)))
        if prev.rd:
            regs[prev.rd] = prev.value or 0
        op = prev.insn & 0x7f
        flush = 0
        if prev.rd and not forward:               # its reader is in ID while it is in WB
            ready[prev.rd] = clock + 3
        elif op == 0x03 and prev.rd:
            ready[prev.rd] = clock + 1 + load_use
        if prev.trap or prev.insn == 0x30200073 or (op == 0x0f and prev.insn >> 12 & 7 == 1) \
                or guess != cur.pc:
            flush = 2
        stall = max([0] + [ready.get(r, 0) - (clock + 1 + flush) for r in reads(cur.insn)])
        lost.append((stall, flush))
        clock += 1 + stall + flush
        if cur.cycle != clock:
            return lost, (f"pc {cur.pc:08x} finished {cur.cycle - prev.cycle} clocks after "
                          f"pc {prev.pc:08x}, the model says {1 + stall + flush}")
    return lost, None


def check_timing(steps, predict=True, load_use=LOAD_USE, forward=1):
    """None, or the first surprise."""
    return timing(steps, predict, load_use, forward)[1]


def add_coverage(total, cov):
    for name, (kind, n) in cov.items():
        total[name] = (kind, total.get(name, (kind, 0))[1] + n)
