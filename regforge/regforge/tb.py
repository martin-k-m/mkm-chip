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
        return self.stored[addr] | self.ro[addr]


class Bench:
    """Builds the test steps and keeps the model in step with them."""

    def __init__(self, block, event="set_i"):
        self.block, self.model, self.lines = block, Model(block), []
        self.aw = block.addr_width
        self.event = event  # which signal a hardware event is written to

    def emit(self, line):
        self.lines.append("    " + line)

    def drive_ro(self, reg, value):
        for f in reg.fields_of("ro"):
            self.emit(f"{reg.name}_{f.name}_i = {f.width}'h{(value & f.mask) >> f.lsb:x};")
        self.model.ro[reg.offset] = value & reg.mask("ro")

    def _pulse(self, sets):
        for offset, bits in sets.items():
            reg = self.model.regs[offset]
            for f in reg.fields_of("w1c"):
                value = (bits & f.mask) >> f.lsb
                self.emit(f"{reg.name}_{f.name}_{self.event} = {f.width}'h{value:x};")

    def write(self, addr, data, strobe=0xF, sets=None):
        sets = sets or {}
        self._pulse(sets)
        err = int(addr not in self.model.regs)
        self.emit(f"bus_write_op({self.aw}'h{addr:x}, 32'h{data:08x}, 4'h{strobe:x}, 1'b{err});")
        self.model.clock((addr, data, strobe), sets)

    def idle(self, sets=None, addr=0, junk=0xFFFFFFFF):
        sets = sets or {}
        self._pulse(sets)
        self.emit(f"idle_op({self.aw}'h{addr:x}, 32'h{junk:08x});")
        self.model.clock(None, sets)

    def expect(self):
        values = ", ".join(f"32'h{self.model.read(o):08x}" for o in self.model.regs)
        self.emit(f"expect_state({values});")


def unmapped_addresses(block):
    """Addresses that must not hit: unaligned ones and near misses of real ones."""
    top = (1 << block.addr_width) - 1
    mapped = {r.offset for r in block.registers}
    near = {o + 1 for o in mapped} | {o + 2 for o in mapped} | {top, top - 3}
    near |= {o ^ (1 << bit) for o in mapped for bit in range(2, block.addr_width)}
    return sorted(a for a in near - mapped if 0 <= a <= top)


def sequence(block, seed, steps, apb=False):
    bench = Bench(block, "ev" if apb else "set_i")
    regs, holes = block.registers, unmapped_addresses(block)
    all_sets = {r.offset: r.mask("w1c") for r in regs if r.fields_of("w1c")}

    bench.emit("// 1. Reset values")
    bench.expect()
    bench.emit("// 2. Ones, zeros, then one byte lane at a time")
    for r in regs:
        bench.drive_ro(r, 0xA5A5A5A5)
        for data, strobe in [(0xFFFFFFFF, 0xF), (0, 0xF)] + [(0xFFFFFFFF, 1 << b) for b in range(4)]:
            bench.write(r.offset, data, strobe)
            bench.expect()
        bench.drive_ro(r, 0x5A5A5A5A)
        bench.expect()
    bench.emit("// 3. w1c: set, write 0, write 1, and set in the same cycle as a clear")
    for offset in all_sets:
        for data, strobe, sets in [(0, 0xF, {}), (0xFFFFFFFF, 0xF, {}), (0, 0xF, all_sets),
                                   (0xFFFFFFFF, 0xF, all_sets)]:
            bench.idle(sets=all_sets)
            bench.write(offset, data, strobe, sets)
            bench.expect()
        for lane in range(4):
            bench.idle(sets=all_sets)
            bench.write(offset, 0xFFFFFFFF, 1 << lane)
            bench.expect()
    bench.emit("// 4. Unmapped addresses read 0, raise bus_err and change nothing")
    for addr in holes:
        bench.emit(f"read_check({bench.aw}'h{addr:x}, 32'h0, 1'b1, \"unmapped read\");")
        bench.write(addr, 0xFFFFFFFF)
    bench.expect()
    bench.emit("// 5. Idle bus with junk on the write lines, on a real address")
    for r in regs:
        bench.idle(addr=r.offset, junk=~bench.model.read(r.offset) & 0xFFFFFFFF)
    bench.expect()

    bench.emit(f"// 6. {steps} random cycles, seed {seed}")
    rng = random.Random(seed)
    for _ in range(steps):
        reg = rng.choice(regs)
        if rng.random() < 0.3:
            bench.drive_ro(reg, rng.getrandbits(32))
        sets = {o: rng.getrandbits(32) & m for o, m in all_sets.items() if rng.random() < 0.3}
        addr = reg.offset if rng.random() < 0.85 or not holes else rng.choice(holes)
        if rng.random() < 0.7:
            bench.write(addr, rng.getrandbits(32), rng.getrandbits(4), sets)
        else:
            bench.idle(sets, addr, rng.getrandbits(32))
        bench.expect()

    bench.emit("// 7. Reset between clock edges: outputs must clear without a clock")
    for r in regs:
        bench.write(r.offset, ~r.reset & 0xFFFFFFFF)
    bench.idle(sets=all_sets)
    bench.emit("rst_n = 0;")
    bench.emit("#1;")
    for r in regs:
        for f in r.fields_of("rw", "w1c"):
            bench.emit(f"check({r.name}_{f.name}_o, {f.width}'h{f.reset:x}, \"async reset\");")
    bench.emit("@(negedge clk);")
    bench.emit("rst_n = 1;")
    bench.model.reset()
    bench.expect()

    if apb:
        bench.emit("// 8. Reads with PSTRB high: an APB master sends 0, the block must not rely on it")
        bench.idle(sets=all_sets)
        bench.emit("read_strb = 4'hf;")
        bench.expect()
        bench.emit("read_strb = 4'h0;")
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
    """expect_state: read every register and check every hardware output."""
    # Ports end in _o or _i, so an argument that ends in _exp can never hide one.
    args = ", ".join(f"input [31:0] {r.name}_exp" for r in block.registers)
    state = []
    for r in block.registers:
        state.append(f"    read_check({block.addr_width}'h{r.offset:x}, {r.name}_exp, 1'b0, "
                     f"\"{r.name} read\");")
        state += [f"    check({r.name}_{f.name}_o, {r.name}_exp{f.sel}, \"{r.name}_{f.name}_o\");"
                  for f in r.fields_of("rw", "w1c")]
    return [f"  task expect_state({args});", *state, "  endtask"]


def generate(block, seed=1, steps=200):
    aw, regs, hw = block.addr_width, block.registers, block.hw_ports()
    top = f"{block.name}_regs"
    signals = [f"  logic {vrange(w):<7} {n}{' = 0' if d == 'input' else ''};"
               for d, w, n, _, _ in hw]
    names = ["clk", "rst_n", "bus_valid", "bus_write", "bus_addr", "bus_wdata", "bus_wstrb",
             "bus_rdata", "bus_err"] + [port[2] for port in hw]
    connects = ",\n".join(f"    .{n}({n})" for n in names)
    clear_sets = [f"    {r.name}_{f.name}_set_i = 0;" for r in regs for f in r.fields_of("w1c")]

    hole = (unmapped_addresses(block) or [0])[0]
    return "\n".join([
        "// Generated by regforge. Change the register map, not this file.",
        "`timescale 1ns/1ns",
        f"module tb_{top};",
        "  logic clk = 0, rst_n = 0, bus_valid = 0, bus_write = 0;",
        f"  logic {vrange(aw):<7} bus_addr = 0;",
        "  logic [31:0]  bus_wdata = 0;",
        "  logic [3:0]   bus_wstrb = 0;",
        "  logic [31:0]  bus_rdata;",
        "  logic         bus_err;",
        *signals,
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
        "  task tick;",
        "    @(negedge clk);",
        "    bus_valid = 0;",
        *clear_sets,
        "  endtask",
        "",
        f"  task bus_write_op(input [{aw - 1}:0] addr, input [31:0] data, input [3:0] strb, input err);",
        "    bus_valid = 1; bus_write = 1; bus_addr = addr; bus_wdata = data; bus_wstrb = strb;",
        "    #1 check(bus_err, err, \"bus_err on write\");",
        "    tick;",
        "  endtask",
        "",
        f"  task read_check(input [{aw - 1}:0] addr, input [31:0] want, input err, input string what);",
        "    // Junk on the write lines: a read must not change anything.",
        "    bus_valid = 1; bus_write = 0; bus_addr = addr; bus_wdata = ~want; bus_wstrb = 4'hf;",
        "    #1;",
        "    check(bus_rdata, want, what);",
        "    check(bus_err, err, \"bus_err on read\");",
        "    tick;",
        "  endtask",
        "",
        f"  task idle_op(input [{aw - 1}:0] addr, input [31:0] junk);",
        "    bus_valid = 0; bus_write = 1; bus_addr = addr; bus_wdata = junk; bus_wstrb = 4'hf;",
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
