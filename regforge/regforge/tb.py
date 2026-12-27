"""Write a self-checking testbench. Expected values come from a small Python model."""
import random

from .rtl import vrange


class Model:
    """What the registers should hold. Written from the rules, not from the RTL."""

    def __init__(self, block):
        self.regs = {r.offset: r for r in block.registers}
        self.ro = {offset: 0 for offset in self.regs}  # values the hardware drives
        self.reset()

    def reset(self):
        self.stored = {offset: r.reset for offset, r in self.regs.items()}

    def clock(self, write=None, sets=None):
        """One rising edge. write is (addr, data, strobe), sets is {offset: bits}."""
        if write and write[0] in self.regs:
            addr, data, strobe = write
            reg = self.regs[addr]
            mask = sum(0xFF << (8 * byte) for byte in range(4) if strobe >> byte & 1)
            rw = reg.mask("rw") & mask
            self.stored[addr] = (self.stored[addr] & ~rw) | (data & rw)
            self.stored[addr] &= ~(data & mask & reg.mask("w1c"))
        for offset, bits in (sets or {}).items():  # applied last: set beats clear
            self.stored[offset] |= bits

    def read(self, addr):
        """What a read gives before the next rising edge."""
        return self.stored[addr] | self.ro[addr]


class Bench:
    """Builds the test steps and keeps the model in step with them.

    Hardware inputs are written to <reg>_<field>_ev. The next access puts them on the
    real input, in the clock where the block sees that access, so an input always
    changes in the same clock as a read or a write.
    """

    def __init__(self, block):
        self.block, self.model, self.lines = block, Model(block), []
        self.aw = block.addr_width

    def emit(self, line):
        self.lines.append("    " + line)

    def drive_ro(self, reg, value):
        for f in reg.fields_of("ro"):
            self.emit(f"{reg.name}_{f.name}_ev = {f.width}'h{(value & f.mask) >> f.lsb:x};")
        self.model.ro[reg.offset] = value & reg.mask("ro")

    def _pulse(self, sets):
        for offset, bits in sets.items():
            reg = self.model.regs[offset]
            for f in reg.fields_of("w1c"):
                value = (bits & f.mask) >> f.lsb
                self.emit(f"{reg.name}_{f.name}_ev = {f.width}'h{value:x};")

    def write(self, addr, data, strobe=0xF, sets=None):
        sets = sets or {}
        self._pulse(sets)
        err = int(addr not in self.model.regs)
        self.emit(f"bus_write_op({self.aw}'h{addr:x}, 32'h{data:08x}, 4'h{strobe:x}, 1'b{err});")
        self.model.clock((addr, data, strobe), sets)

    def idle(self, sets=None, addr=0, junk=0xFFFFFFFF, quiet=False):
        """A clock without an access. quiet: every control line is low, not only the valid line."""
        sets = sets or {}
        self._pulse(sets)
        self.emit(f"idle_op({self.aw}'h{addr:x}, 32'h{junk:08x}, 1'b{int(not quiet)});")
        self.model.clock(None, sets)

    def read(self, addr, sets=None):
        """A read in the clock of a hardware event must still give the value from before it."""
        sets = sets or {}
        self._pulse(sets)
        self.emit(f"read_check({self.aw}'h{addr:x}, 32'h{self.model.read(addr):08x}, 1'b0, "
                  f"\"{self.model.regs[addr].name} read\");")
        self.model.clock(None, sets)

    def expect(self, first=None):
        """Check everything. first is the offset to read first: the one that just changed.
        Reads take a clock each, so a value that comes late is only seen by an early read."""
        offsets = list(self.model.regs)
        start = offsets.index(first) if first is not None else 0
        values = ", ".join(f"32'h{self.model.read(o):08x}" for o in offsets)
        self.emit(f"expect_state({start}, {values});")


def unmapped_addresses(block):
    """Addresses that must not hit: unaligned ones and near misses of real ones."""
    top = (1 << block.addr_width) - 1
    mapped = {r.offset for r in block.registers}
    near = {o + 1 for o in mapped} | {o + 2 for o in mapped} | {top, top - 3}
    near |= {o ^ (1 << bit) for o in mapped for bit in range(2, block.addr_width)}
    return sorted(a for a in near - mapped if 0 <= a <= top)


def unused_words(block, limit=64):
    """Every aligned address with no register, or [] if the address space has more words than limit."""
    used = {r.offset for r in block.registers}
    words = range(0, 1 << block.addr_width, 4)
    return [a for a in words if a not in used] if len(words) <= limit else []


def sequence(block, seed, steps, apb=False):
    bench = Bench(block)
    regs, holes = block.registers, unmapped_addresses(block)
    all_sets = {r.offset: r.mask("w1c") for r in regs if r.fields_of("w1c")}

    bench.emit("// 1. Reset values")
    bench.expect()
    bench.emit("// 2. Ones, zeros, then one byte lane at a time")
    for r in regs:
        bench.drive_ro(r, 0xA5A5A5A5)
        for data, strobe in [(0xFFFFFFFF, 0xF), (0, 0xF)] + [(0xFFFFFFFF, 1 << b) for b in range(4)]:
            bench.write(r.offset, data, strobe)
            bench.expect(r.offset)
        bench.drive_ro(r, 0x5A5A5A5A)
        bench.expect(r.offset)
    bench.emit("// 3. w1c: set, write 0, write 1, and set in the same cycle as a clear")
    for offset in all_sets:
        for data, strobe, sets in [(0, 0xF, {}), (0xFFFFFFFF, 0xF, {}), (0, 0xF, all_sets),
                                   (0xFFFFFFFF, 0xF, all_sets)]:
            bench.idle(sets=all_sets)
            bench.write(offset, data, strobe, sets)
            bench.expect(offset)
        for lane in range(4):
            bench.idle(sets=all_sets)
            bench.write(offset, 0xFFFFFFFF, 1 << lane)
            bench.expect(offset)
        bench.write(offset, 0xFFFFFFFF)
        bench.read(offset, all_sets)
        bench.expect(offset)
        bench.write(offset, 0xFFFFFFFF)
        for half in (0x55555555, 0xAAAAAAAA):  # events on different bits, one clock apart
            bench.idle(sets={offset: all_sets[offset] & half})
        bench.expect(offset)
        bench.write(offset, 0xFFFFFFFF)
        bench.idle(sets=all_sets, quiet=True)
        bench.expect(offset)
    bench.emit("// 4. Unmapped addresses read 0, raise bus_err and change nothing")
    for addr in holes:
        bench.emit(f"read_check({bench.aw}'h{addr:x}, 32'h0, 1'b1, \"unmapped read\");")
        bench.write(addr, 0xFFFFFFFF)
    bench.expect()
    bench.emit("// 5. Idle bus with junk on the write lines, on a real address")
    for r in regs:
        bench.idle(addr=r.offset, junk=~bench.model.read(r.offset) & 0xFFFFFFFF)
    bench.expect()
    for r in regs:  # hardware inputs that change while the bus is quiet
        bench.drive_ro(r, 0x3C3C3C3C)
        bench.idle(quiet=True)
        bench.expect(r.offset)
    for r in regs:  # quiet clocks, then a write
        if r.fields_of("rw", "w1c"):
            bench.idle(sets=all_sets, quiet=True)
            bench.idle(quiet=True)
            bench.write(r.offset, (~bench.model.read(r.offset) | r.mask("w1c")) & 0xFFFFFFFF)
            bench.expect(r.offset)

    bench.emit("// 6. Writes with no gap, two to each register: none may be lost")
    for order in (regs, regs[::-1]):
        for r in order:
            for strobe in (0x3, 0xC):
                bench.write(r.offset, ~bench.model.read(r.offset) & 0xFFFFFFFF, strobe)
        bench.expect(order[-1].offset)

    bench.emit(f"// 7. {steps} random accesses, seed {seed}")
    rng = random.Random(seed)
    for _ in range(steps):
        reg = rng.choice(regs)
        if rng.random() < 0.3:
            bench.drive_ro(reg, rng.getrandbits(32))
        sets = {o: rng.getrandbits(32) & m for o, m in all_sets.items() if rng.random() < 0.3}
        addr = reg.offset if rng.random() < 0.85 or not holes else rng.choice(holes)
        kind = rng.random()
        if kind < 0.6:
            bench.write(addr, rng.getrandbits(32), rng.getrandbits(4), sets)
        elif kind < 0.8:
            bench.read(reg.offset, sets)
        else:
            bench.idle(sets, addr, rng.getrandbits(32), quiet=rng.random() < 0.5)
        if rng.random() < 0.7:  # else the next access follows with no gap
            bench.expect(reg.offset)

    bench.emit("// 8. Reset between clock edges: outputs must clear without a clock")
    # Every stored bit must differ from its reset value, or nobody sees the reset. A w1c bit that
    # resets to 1 has to be cleared for that, and must get no event.
    opposite = {r.offset: ~r.reset & 0xFFFFFFFF | r.mask("w1c") for r in regs}
    events = {o: m & ~bench.model.regs[o].reset for o, m in all_sets.items()}
    for r in regs:
        bench.write(r.offset, opposite[r.offset])
    bench.idle(sets=events)
    bench.emit("rst_n = 0;")
    bench.emit("#1;")
    for r in regs:
        for f in r.fields_of("rw", "w1c"):
            bench.emit(f"check({r.name}_{f.name}_o, {f.width}'h{f.reset:x}, \"async reset\");")
    bench.emit("@(negedge clk);")
    bench.emit("rst_n = 1;")
    bench.model.reset()
    bench.emit("// The first access after reset must already work, on every register")
    for r in regs:
        bench.write(r.offset, opposite[r.offset], sets=events)
        bench.expect(r.offset)
        bench.emit("rst_n = 0;")
        bench.emit("@(negedge clk);")
        bench.emit("rst_n = 1;")
        bench.model.reset()

    # APB masters send 0 on reads. The simple bus reads with strobes high up to here.
    bench.emit("// 9. Reads with the strobes the other way round: they must make no difference")
    for r in regs:  # no register may hold 0, or a read that wrongly gives 0 looks right
        bench.write(r.offset, ~r.reset & 0xFFFFFFFF)
    bench.idle(sets=all_sets)
    bench.emit(f"read_strb = 4'h{'f' if apb else '0'};")
    for r in regs:
        bench.drive_ro(r, 0xC3C3C3C3)
    bench.expect()
    bench.expect()  # these outputs are looked at after the reads above
    for addr in holes[:1]:
        bench.emit(f"read_check({bench.aw}'h{addr:x}, 32'h0, 1'b1, \"unmapped read\");")

    bench.emit("// 10. What scripts/coverage.py found missing: every strobe, every order, every unused word")
    bench.emit(f"read_strb = 4'h{'0' if apb else 'f'};")
    for r in regs:
        for strobe in range(16):
            bench.write(r.offset, ~bench.model.read(r.offset) & 0xFFFFFFFF, strobe)
            bench.read(r.offset)
    for first in regs:
        for second in regs:
            for kinds in range(4):  # read or write, then read or write, with no gap
                for reg, write in ((first, kinds & 1), (second, kinds & 2)):
                    if write:
                        bench.write(reg.offset, ~bench.model.read(reg.offset) & 0xFFFFFFFF)
                    else:
                        bench.read(reg.offset)
        bench.expect()
    for addr in sorted(({r.offset + 3 for r in regs} | set(unused_words(block))) - set(holes)):
        bench.emit(f"read_check({bench.aw}'h{addr:x}, 32'h0, 1'b1, \"unmapped read\");")
        bench.write(addr, 0xFFFFFFFF)
    bench.expect()
    return bench.lines


CHECK_TASK = [
    "  task check(input [31:0] got, input [31:0] want, input string what);",
    "    checks++;",
    "    if (got !== want) begin  // !== so that X counts as wrong",
    "      errors++;",
    "      if (errors <= 10) $display(\"FAIL %0s: got %h want %h at %0t\", what, got, want, $time);",
    "    end",
    "  endtask",
]


def expect_task(block):
    """expect_state: check every hardware output at once, then read every register."""
    # Ports end in _o or _i, so an argument that ends in _exp can never hide one.
    args = ", ".join(f"input [31:0] {r.name}_exp" for r in block.registers)
    outputs = [f"    check({r.name}_{f.name}_o, {r.name}_exp{f.sel}, \"{r.name}_{f.name}_o\");"
               for r in block.registers for f in r.fields_of("rw", "w1c")]
    reads = [f"        {i}: read_check({block.addr_width}'h{r.offset:x}, {r.name}_exp, 1'b0, \"{r.name} read\");"
             for i, r in enumerate(block.registers)]
    return [f"  task expect_state(input int first, {args});",
            "    // No clock has passed since the last access, so a late output is still wrong here.",
            *outputs,
            f"    for (int i = 0; i < {len(reads)}; i++)",
            f"      case ((first + i) % {len(reads)})", *reads,
            "      endcase", "  endtask"]


def hardware_side(block):
    """The parts of both testbenches that drive and watch the hardware ports, by name."""
    hw = block.hw_ports()
    inputs = [(n, f"{r.name}_{f.name}_ev", w) for d, w, n, r, f in hw if d == "input"]
    events = [(n, f"{r.name}_{f.name}_ev") for d, _, n, r, f in hw if d == "input" and f.access == "w1c"]
    outs = [(n, w) for d, w, n, _, _ in hw if d == "output"]
    side = {"signals": [f"  logic {vrange(w):<7} {n}{' = 0' if d == 'input' else ''};" for d, w, n, _, _ in hw]
            + [f"  logic {vrange(w):<7} {ev} = 0;" for _, ev, w in inputs],
            "deliver": [f"    {n} = {ev};" for n, ev, _ in inputs] + [f"    {ev} = 0;" for _, ev in events],
            "clear": [f"    {n} = 0;" for n, _ in events],
            "remember": [], "unchanged": []}
    if outs:
        # Every register output, glued together, to check that nothing moves before the clock.
        high = sum(w for _, w in outs) - 1
        side["signals"] += [f"  wire [{high}:0] hw_out = {{{', '.join(n for n, _ in outs)}}};",
                            f"  logic [{high}:0] hw_before;"]
        side["remember"] = ["    hw_before = hw_out;"]
        side["unchanged"] = ["    check(hw_out === hw_before, 32'h1, \"outputs moved before the clock\");"]
    return side


def generate(block, seed=1, steps=200):
    aw, hw = block.addr_width, block.hw_ports()
    top = f"{block.name}_regs"
    side = hardware_side(block)
    names = ["clk", "rst_n", "bus_valid", "bus_write", "bus_addr", "bus_wdata", "bus_wstrb",
             "bus_rdata", "bus_err"] + [port[2] for port in hw]
    connects = ",\n".join(f"    .{n}({n})" for n in names)
    hole = (unmapped_addresses(block) or [0])[0]
    return "\n".join([
        "// Generated by regforge. Change the register map, not this file.",
        "`timescale 1ns/1ns",
        f"module tb_{top};",
        "  logic clk = 0, rst_n = 0, bus_valid = 0, bus_write = 0;",
        f"  logic {vrange(aw):<7} bus_addr = 0;",
        "  logic [31:0]  bus_wdata = 0;",
        "  logic [3:0]   bus_wstrb = 0;",
        "  logic [3:0]   read_strb = 4'hf;",
        "  logic [31:0]  bus_rdata;",
        "  logic         bus_err;",
        *side["signals"],
        "  int errors = 0, checks = 0;",
        "",
        f"  {top} dut (",
        connects,
        "  );",
        "",
        "  always #5 clk = ~clk;",
        "",
        *CHECK_TASK,
        "",
        "  // Every task starts and ends on a falling edge; the DUT samples on the rising one.",
        f"  task drive(input valid, input write, input [{aw - 1}:0] addr, input [31:0] data, input [3:0] strb);",
        *side["remember"],
        "    bus_valid = valid; bus_write = write; bus_addr = addr; bus_wdata = data; bus_wstrb = strb;",
        *side["deliver"],
        "    #1;",
        *side["unchanged"],
        "  endtask",
        "",
        "  task tick;",
        "    @(negedge clk);",
        "    bus_valid = 0;",
        *side["clear"],
        "  endtask",
        "",
        f"  task bus_write_op(input [{aw - 1}:0] addr, input [31:0] data, input [3:0] strb, input err);",
        "    drive(1'b1, 1'b1, addr, data, strb);",
        "    check(bus_err, err, \"bus_err on write\");",
        "    tick;",
        "  endtask",
        "",
        f"  task read_check(input [{aw - 1}:0] addr, input [31:0] want, input err, input string what);",
        "    // Junk on the write lines: a read must not change anything.",
        "    drive(1'b1, 1'b0, addr, ~want, read_strb);",
        "    check(bus_rdata, want, what);",
        "    check(bus_err, err, \"bus_err on read\");",
        "    tick;",
        "  endtask",
        "",
        f"  task idle_op(input [{aw - 1}:0] addr, input [31:0] junk, input busy);",
        "    drive(1'b0, busy, addr, junk, {4{busy}});",
        "    tick;",
        "  endtask",
        "",
        *expect_task(block),
        "",
        "  initial begin",
        "    repeat (2) @(negedge clk);",
        "    rst_n = 1;",
        f"    bus_addr = {aw}'h{hole:x};",
        "    #1 check(bus_err, 1'b0, \"bus_err with bus idle\");",
        "    @(negedge clk);",
        *sequence(block, seed, steps),
        "    if (errors != 0) $fatal(1, \"FAIL: %0d of %0d checks\", errors, checks);",
        "    $display(\"PASS: %0d checks\", checks);",
        "    $finish(0);",
        "  end",
        "endmodule",
        ""])
