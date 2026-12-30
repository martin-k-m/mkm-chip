"""Writes random RV32I programs that are full of hazards.

Few registers are used and the last ones written are read again soon, so
almost every instruction depends on one just before it. Every program ends:
branches go forward, except loops with a counter that nothing else touches.

Fixed registers: x31 data pointer, x28 loop counter, x29 and x30 trap handler,
x27 where to go on after a jump to an address without memory.
"""
import random

POOL = range(1, 10)
R_OPS = "add sub sll slt sltu xor srl sra or and".split()
I_OPS = "addi slti sltiu xori ori andi".split()
SHIFTS = "slli srli srai".split()
BRANCHES = "beq bne blt bge bltu bgeu".split()
INTERESTING = (0, 1, -1, 2, -2048, 2047, 0x7fffffff, -0x80000000, 0xff, 0x80, 0x8000)

HEAD = """
    .section .text.init
    .globl _start
    .option norelax
_start:
    la   x30, handler
    csrw mtvec, x30
    csrw mscratch, x0
    csrw minstreth, x0
    csrw minstret, x0
    la   x31, data
"""
# The handler looks at the cause, then returns to the next instruction. After an
# instruction access fault there is none, so it goes to the address in x27.
TAIL = """
finish:
    la   x30, tohost
    li   x29, 1
    sw   x29, 0(x30)
1:  j    1b
    .align 2
handler:
    csrr x29, mcause
    csrr x30, mtval
    csrr x29, mstatus
    csrr x30, mepc
    addi x30, x30, 4
    csrr x29, mcause
    addi x29, x29, -1
    bnez x29, 1f
    mv   x30, x27
1:  csrw mepc, x30
    la   x29, fromhost
    sw   x0, 0(x29)
    mret
    .section .tohost, "aw", @progbits
    .globl tohost, fromhost
    .align 6
tohost:   .dword 0
fromhost: .dword 0
"""

# Addresses of CSRs that this core does not have, and Spike as it is started here neither.
NO_CSR = (0x7c0, 0xfff, 0xc00, 0xc02, 0xc80, 0x100, 0x180, 0x302, 0x306, 0x7b0, 0xb01, 0xb20, 0xb81, 0xba0, 0x723)


def nowhere(r):
    """An address without memory, here and on Spike (which has devices below 0x20000000)."""
    return r.choice((0x7fffffc0, 0x80020000, 0xffffff00, r.randrange(0x20000000, 0x7fffff00, 4),
                     r.randrange(0x80020000, 0xffffff00, 4)))


def illegal(r, fields):
    """A word that is no RV32I, Zicsr or Zifencei instruction. fields: random rd, rs1, rs2."""
    f3, f7 = r.getrandbits(3), r.getrandbits(7)
    return r.choice((
        lambda: r.choice((0, 0xffffffff)),
        lambda: r.choice([w for w in (r.getrandbits(16) for _ in range(20)) if w & 3 != 3]),    # compressed
        lambda: r.getrandbits(25) << 7 | r.choice([n for n in range(3, 128, 4) if n not in OPCODES]),
        lambda: 0x67 | r.randint(1, 7) << 12 | r.getrandbits(12) << 20 | fields,                # JALR
        lambda: 0x63 | r.choice((2, 3)) << 12 | f7 << 25 | fields,                              # branch
        lambda: 0x03 | r.choice((3, 6, 7)) << 12 | f7 << 25 | fields,                           # load
        lambda: 0x23 | r.randint(3, 7) << 12 | f7 << 25 | fields,                               # store
        lambda: 0x13 | 1 << 12 | r.randint(1, 127) << 25 | fields,                              # SLLI
        lambda: 0x13 | 5 << 12 | r.choice([n for n in range(128) if n not in (0, 32)]) << 25 | fields,
        lambda: 0x33 | f3 << 12 | r.choice([n for n in range(128) if n not in (0, 32)]) << 25 | fields,
        lambda: 0x40000033 | r.choice((1, 2, 3, 4, 6, 7)) << 12 | fields,
        lambda: 0x0f | r.randint(2, 7) << 12 | f7 << 25 | fields,                               # FENCE
        lambda: 0x73 | 4 << 12 | f7 << 25 | fields,                                             # SYSTEM
        lambda: r.choice((0x10200073, 0x00200073, 0x7b200073, 0x12000073)),                     # SRET, URET, DRET, SFENCE.VMA
        lambda: r.choice((0x00000073, 0x00100073, 0x30200073, 0x10500073)) | r.randint(1, 31) << r.choice((7, 15)),
    ))()


OPCODES = {0x37, 0x17, 0x6f, 0x67, 0x63, 0x03, 0x23, 0x13, 0x33, 0x0f, 0x73}


class Program:
    def __init__(self, seed, blocks=220):
        self.rng = random.Random(seed)
        self.lines, self.recent, self.table, self.labels = [], [1, 2, 3], [], 0
        self.keep = set()                         # registers rd() must not pick
        for reg in POOL:
            self.emit(f"li x{reg}, {self.value()}")
        for _ in range(blocks):
            self.block()
        # Loads and stores hit data - 512 .. data + 511. The table sits after
        # that, holds addresses and instructions, and is never overwritten.
        self.words = [f"    .word {self.value()}" for _ in range(256)]
        self.text = self.render(self.lines)

    def render(self, lines):
        """The whole source file around these instruction lines and labels."""
        table = [f"    .word {t}" for t in self.table]
        return "\n".join([HEAD, *lines, TAIL, "    .data", "    .align 2",
                          *self.words[:128], "data:", *self.words[128:], *table, ""])

    def value(self):
        r = self.rng
        return r.choice(INTERESTING) if r.random() < 0.4 else r.getrandbits(32) - (1 << 31)

    def emit(self, text):
        self.lines.append("    " + text)

    def label(self):
        self.labels += 1
        return f"L{self.labels}"

    def rs(self):
        """A source register: usually one that was written a moment ago."""
        r = self.rng.random()
        if r < 0.75:
            return f"x{self.rng.choice(self.recent[-3:])}"
        return "x0" if r < 0.80 else f"x{self.rng.choice(POOL)}"

    def rd(self):
        if self.rng.random() < 0.06:
            return "x0"
        reg = self.rng.choice([x for x in POOL if x not in self.keep])
        self.recent.append(reg)
        return f"x{reg}"

    def slot(self, word):
        """Put a constant in the table; returns its address as offset(x31)."""
        self.table.append(word)
        return f"{512 + 4 * (len(self.table) - 1)}(x31)"

    # ---- building blocks --------------------------------------------------
    def alu(self):
        r, pick = self.rng, self.rng.random()
        if pick < 0.50:
            a, b = self.rs(), self.rs()
            self.emit(f"{r.choice(R_OPS)} {self.rd()}, {a}, {b}")
        elif pick < 0.78:
            a = self.rs()
            self.emit(f"{r.choice(I_OPS)} {self.rd()}, {a}, {r.randint(-2048, 2047)}")
        elif pick < 0.90:
            a = self.rs()
            self.emit(f"{r.choice(SHIFTS)} {self.rd()}, {a}, {r.randint(0, 31)}")
        else:
            self.emit(f"{r.choice(('lui', 'auipc'))} {self.rd()}, {r.getrandbits(20):#x}")

    def pointer(self, size):
        """A legal address, as offset(register), made in one of three ways."""
        r, pick = self.rng, self.rng.random()
        if pick < 0.5:
            return f"{r.randrange(-512, 512, size)}(x31)"
        a = r.choice(POOL)
        self.recent.append(a)
        if pick < 0.8:                            # computed: comes from the ALU
            self.emit(f"andi x{a}, {self.rs()}, {0xff & -size:#x}")
            self.emit(f"add x{a}, x{a}, x31")
        else:                                     # loaded: load-use on the address
            self.emit(f"lw x{a}, {self.slot(f'data + {r.randrange(0, 256, 4)}')}")
        return f"{r.randrange(-256, 256, size)}(x{a})"

    def load(self):
        op = self.rng.choice(("lb", "lbu", "lh", "lhu", "lw", "lw"))
        where = self.pointer({"b": 1, "h": 2, "w": 4}[op[1]])
        rd = self.rd()
        self.emit(f"{op} {rd}, {where}")
        if rd != "x0" and self.rng.random() < 0.4:   # use it at once
            self.user(rd)

    def user(self, reg):
        """An instruction of any kind that reads reg."""
        r = self.rng
        kind = r.randrange(6)
        if kind == 0:
            self.emit(f"{r.choice(R_OPS)} {self.rd()}, {reg}, {reg}")
        elif kind == 1:
            self.emit(f"{r.choice(R_OPS)} {self.rd()}, x{r.choice(POOL)}, {reg}")
        elif kind == 2:
            self.emit(f"{r.choice(('sb', 'sh', 'sw'))} {reg}, {r.randrange(-512, 512, 4)}(x31)")
        elif kind == 3:
            self.emit(f"{r.choice(('csrrw', 'csrrs', 'csrrc'))} {self.rd()}, mscratch, {reg}")
        elif kind == 4:
            self.skip(f"{r.choice(BRANCHES)} {reg}, x{r.choice(POOL)}, ")
        else:
            self.emit(f"{r.choice(I_OPS)} {self.rd()}, {reg}, {r.randint(-2048, 2047)}")

    def store(self):
        op = self.rng.choice(("sb", "sh", "sw", "sw"))
        where = self.pointer({"b": 1, "h": 2, "w": 4}[op[1]])
        self.emit(f"{op} {self.rs()}, {where}")
        if self.rng.random() < 0.3:                  # read the same bytes back
            self.emit(f"l{op[1]} {self.rd()}, {where}")

    def skip(self, jump):
        """A jump over one to four small blocks."""
        end = self.label()
        self.emit(jump + end)
        for _ in range(self.rng.randint(1, 4)):
            self.rng.choice((self.alu, self.alu, self.load, self.store))()
        self.lines.append(f"{end}:")

    def branch(self):
        a, b = self.rs(), self.rs()
        self.skip(f"{self.rng.choice(BRANCHES)} {a}, {b}, ")

    def jump(self):
        r, kind = self.rng, self.rng.randrange(3)
        if kind == 0:
            self.skip(f"jal {self.rd()}, ")
            return
        end = self.label()
        a, link = r.choice(POOL), r.choice(("x0", f"x{r.choice(POOL)}"))
        if kind == 1:                             # address from the ALU
            self.emit(f"la x{a}, {end}")
        else:                                     # address from a load
            self.emit(f"lw x{a}, {self.slot(end)}")
        for _ in range(r.choice((0, 0, 1, 2))):   # vary the distance
            self.emit("addi x0, x0, 0")
        self.emit(f"jalr {link}, {r.choice((0, 1))}(x{a})")   # bit 0 is ignored
        self.recent.append(int(link[1:]) or a)
        for _ in range(r.randint(1, 3)):
            self.alu()
        self.lines.append(f"{end}:")
        if link != "x0":
            self.emit(f"add {self.rd()}, {link}, {self.rs()}")

    def loop(self):
        top = self.label()
        self.emit(f"li x28, {self.rng.randint(2, 6)}")
        self.lines.append(f"{top}:")
        for _ in range(self.rng.randint(1, 5)):
            self.rng.choice((self.alu, self.alu, self.load, self.store, self.branch))()
        self.emit("addi x28, x28, -1")
        self.emit(f"bnez x28, {top}")

    def csr(self):
        r, pick = self.rng, self.rng.random()
        if pick < 0.4:
            a = self.rs()
            self.emit(f"{r.choice(('csrrw', 'csrrs', 'csrrc'))} {self.rd()}, mscratch, {a}")
        elif pick < 0.5:                          # minstret, minstreth: also counts, so Spike must agree
            a = self.rs()
            self.emit(f"{r.choice(('csrrw', 'csrrs', 'csrrc'))} {self.rd()}, {r.choice(('0xb02', '0xb82'))}, {a}")
        elif pick < 0.65:                         # those, or one that reads 0
            n = r.randint(3, 31)
            self.emit(f"csrr {self.rd()}, {r.choice((0xb02, 0xb02, 0xb82, 0x310, 0xb00 + n, 0xb80 + n, 0x320 + n)):#x}")
        elif pick < 0.7:                          # mcycle: Spike has no clock, so do not look at it
            self.emit(f"csrw {r.choice(('0xb00', '0xb80'))}, {self.rs()}")
        elif pick < 0.8:
            self.emit(f"{r.choice(('csrrwi', 'csrrsi', 'csrrci'))} {self.rd()}, mscratch, {r.randrange(32)}")
        elif pick < 0.9:
            self.emit(f"{r.choice(('csrrsi', 'csrrci'))} {self.rd()}, mstatus, 8")
        else:
            self.emit(f"csrr {self.rd()}, {r.choice(('mcause', 'mtval', 'mepc', 'mhartid', 'mtvec'))}")
        self.emit(f"{r.choice(R_OPS)} {self.rd()}, {self.rs()}, {self.rs()}")

    def trap(self):
        """Something that traps, often with a dependent instruction behind it."""
        r = self.rng
        kind = r.choice((0, 1, 1, 1, 2, 3, 4, 5, 6, 7))
        rd = self.rd()
        fields = r.getrandbits(5) << 7 | r.getrandbits(5) << 15 | r.getrandbits(5) << 20
        if kind == 0:
            self.emit(r.choice(("ecall", "ebreak")))
        elif kind == 1:                           # not RV32I
            self.emit(f".word {illegal(r, fields):#x}")
        elif kind == 2:                           # CSR that does not exist or is read-only
            self.emit(f"{r.choice((f'csrr {rd}, {r.choice(NO_CSR):#x}', f'csrw {r.choice(NO_CSR):#x}, {self.rs()}', f'csrw mhartid, {self.rs()}', f'csrrsi {rd}, mhartid, 1'))}")
        elif kind == 3:
            op, off = r.choice((("lh", 1), ("lhu", 3), ("lw", 1), ("lw", 2), ("lw", 3)))
            self.emit(f"{op} {rd}, {4 * r.randrange(-64, 64) + off}(x31)")
        elif kind == 4:
            op, off = r.choice((("sh", 1), ("sh", 3), ("sw", 1), ("sw", 2), ("sw", 3)))
            self.emit(f"{op} {self.rs()}, {4 * r.randrange(-64, 64) + off}(x31)")
        elif kind == 6:                           # a load or store where no memory is
            a = r.choice(POOL)
            self.emit(f"li x{a}, {nowhere(r):#x}")
            for _ in range(r.choice((0, 0, 1))):
                self.emit("addi x0, x0, 0")
            if r.random() < 0.5:
                self.emit(f"{r.choice(('lb', 'lbu', 'lh', 'lhu', 'lw'))} {rd}, {4 * r.randrange(8)}(x{a})")
            else:
                self.emit(f"{r.choice(('sb', 'sh', 'sw'))} {self.rs()}, {4 * r.randrange(8)}(x{a})")
        elif kind == 7:                           # a jump to where no memory is
            end, a = self.label(), r.choice(POOL)
            self.emit(f"la x27, {end}")
            self.emit(f"li x{a}, {nowhere(r):#x}")
            self.emit(f"jalr {rd}, {4 * r.randrange(8)}(x{a})")
            self.alu()
            self.lines.append(f"{end}:")
        else:                                     # jump to an address that is not a multiple of 4
            end = self.label()
            how = r.randrange(3)
            if how == 0:
                self.emit(f"jal {rd}, {end} + 2")
            elif how == 1:
                self.emit(f"{r.choice(BRANCHES)} {self.rs()}, {self.rs()}, {end} + 2")
            else:
                self.emit(f"la x{r.choice(POOL)}, {end}")
                a = self.lines[-1].split()[1].rstrip(",")
                self.emit(f"jalr {rd}, 2({a})")
            self.alu()
            self.lines.append(f"{end}:")
        if rd != "x0":
            self.emit(f"{r.choice(R_OPS)} {self.rd()}, {rd}, {self.rs()}")

    def fence(self):
        # No WFI here: Spike really waits for an interrupt, and none ever comes.
        self.emit(self.rng.choice(("fence", "fence.i")))

    def patch(self):
        """Self-modifying code: overwrite the next instruction, then FENCE.I."""
        r, here = self.rng, self.label()
        a, b = r.sample(POOL, 2)
        new = 0x13 | r.choice(POOL) << 7 | r.choice(POOL) << 15 | r.getrandbits(12) << 20
        self.emit(f"la x{a}, {here}")
        self.emit(f"lw x{b}, {self.slot(new)}")
        self.emit(f"sw x{b}, 0(x{a})")
        self.emit("fence.i")
        self.lines.append(f"{here}:")
        self.emit("addi x1, x1, 1")

    def call(self):
        """A function called from one or two places in a loop. The return jumps
        to a different address each time, and uses the link register at once."""
        r, top, fn, end = self.rng, self.label(), self.label(), self.label()
        a = r.choice(POOL)
        self.keep = {a}
        self.emit(f"li x28, {r.randint(3, 8)}")
        self.lines.append(f"{top}:")
        for _ in range(r.choice((1, 2, 2))):
            self.emit(f"jal x{a}, {fn}")
            self.alu()
        self.emit("addi x28, x28, -1")
        self.emit(f"bnez x28, {top}")
        self.emit(f"j {end}")
        self.lines.append(f"{fn}:")
        self.emit(f"add {self.rd()}, x{a}, {self.rs()}")
        for _ in range(r.randint(0, 2)):
            self.alu()
        self.emit(f"jalr x0, 0(x{a})")
        self.lines.append(f"{end}:")
        self.keep = set()

    def repatch(self):
        """Run a taken branch, then overwrite it with an ADDI or a load. The
        predictor still holds the branch and must notice and drop it."""
        r, top, here, over = self.rng, self.label(), self.label(), self.label()
        a, b, c = r.sample(POOL, 3)
        if r.random() < 0.5:
            new = 0x13 | c << 7 | r.choice(POOL) << 15 | r.getrandbits(12) << 20
        else:
            new = 0x2003 | c << 7 | 31 << 15 | 4 * r.randrange(64) << 20
        self.keep = {a, b}
        self.emit(f"la x{a}, {here}")
        self.emit(f"lw x{b}, {self.slot(new)}")
        self.emit(f"li x28, {r.randint(3, 5)}")
        self.lines.append(f"{top}:")
        self.lines.append(f"{here}:")
        self.emit(f"beq x0, x0, {over}")
        self.alu()
        self.lines.append(f"{over}:")
        self.emit(f"add {self.rd()}, x{c}, {self.rs()}")
        self.emit(f"sw x{b}, 0(x{a})")
        self.emit("fence.i")
        self.emit("addi x28, x28, -1")
        self.emit(f"bnez x28, {top}")
        self.keep = set()

    def block(self):
        kinds = ((self.alu, 34), (self.load, 18), (self.store, 12), (self.branch, 12),
                 (self.jump, 7), (self.loop, 4), (self.csr, 6), (self.trap, 7),
                 (self.fence, 1), (self.patch, 1), (self.call, 3), (self.repatch, 1))
        self.rng.choices([k for k, _ in kinds], [w for _, w in kinds])[0]()


class Interrupted(Program):
    """The same kind of program, made to be interrupted (tools/irq.py). Its handler also takes the
    external interrupt. It never reads what an interrupt must change: mepc, mcause, mtval, minstret.
    Now and then it switches interrupts off or on, in mstatus or in mie."""

    def csr(self):
        r, pick = self.rng, self.rng.random()
        if pick < 0.5:
            a = self.rs()
            self.emit(f"{r.choice(('csrrw', 'csrrs', 'csrrc'))} {self.rd()}, mscratch, {a}")
        elif pick < 0.8:
            self.emit(f"{r.choice(('csrrsi', 'csrrsi', 'csrrci'))} {self.rd()}, mstatus, 8")
        else:
            a = r.choice(POOL)
            self.emit(f"li x{a}, 0x800")
            self.emit(f"{r.choice(('csrrs', 'csrrs', 'csrrc'))} {self.rd()}, mie, x{a}")
        self.emit(f"{r.choice(R_OPS)} {self.rd()}, {self.rs()}, {self.rs()}")

    def render(self, lines):
        text = super().render(lines)
        for old, new in (
                # MPIE starts at 1. It is 1 again after every MRET, so mstatus reads the same.
                ("    la   x31, data\n", "    la   x31, data\n    li   x29, 0x800\n    csrw mie, x29\n"
                                          "    li   x29, 0x88\n    csrw mstatus, x29\n"),
                ("finish:\n", "finish:\n    csrci mstatus, 8\n"),
                ("handler:\n    csrr x29, mcause\n", "handler:\n    csrr x29, mcause\n    bltz x29, interrupt\n"),
                ("    .section .tohost,", INTERRUPT + "    .section .tohost,")):
            assert text.count(old) == 1
            text = text.replace(old, new)
        return text


# x29 and x30 belong to the handler. A trap handler cannot be interrupted, so it is not disturbed.
INTERRUPT = """interrupt:
    csrr x29, mepc
    csrr x29, mtval
    csrr x29, mstatus
    csrr x29, mip
    la   x30, irq_ack
    lw   x29, 0(x30)
    addi x29, x29, 1
    sw   x29, 0(x30)
    mret
    .data
    .align 2
    .globl irq_ack
irq_ack: .word 0
"""


if __name__ == "__main__":
    import sys
    print(Program(int(sys.argv[1]) if len(sys.argv) > 1 else 0).text)
