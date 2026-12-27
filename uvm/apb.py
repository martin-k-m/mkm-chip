"""The APB agent: sequence item, sequences, driver and monitor.

Timing used everywhere: inputs change on the falling clock edge, and the monitor
looks 4 ns later, 1 ns before the rising edge. What it sees is exactly what the
block's flip-flops are about to capture.
"""
from dataclasses import dataclass

from cocotb.triggers import FallingEdge, Timer
from pyuvm import (ConfigDB, uvm_analysis_port, uvm_driver, uvm_monitor, uvm_sequence,
                   uvm_sequence_item)

SAMPLE_NS = 4  # the clock is 10 ns: falling edge, 5 ns later the rising edge
ACCESS_LIMIT = 16  # clocks to wait for PREADY before giving up


class ApbItem(uvm_sequence_item):
    """One transfer the sequence asks for."""

    def __init__(self, name="item", write=False, addr=0, data=0, strb=0, idle=0):
        super().__init__(name)
        self.write, self.addr, self.data, self.strb = write, addr, data, strb
        self.idle = idle  # clocks with the bus not selected, before SETUP


class ReadAllSeq(uvm_sequence):
    """Read every register once. Run first, so reset values are read back."""

    def __init__(self, name, model):
        super().__init__(name)
        self.model = model

    async def body(self):
        for addr in self.model.regs:
            item = ApbItem(write=False, addr=addr, data=0xFFFFFFFF)
            await self.start_item(item)
            await self.finish_item(item)


class WriteReadSeq(uvm_sequence):
    """Write all ones to one register and read it back, with no idle clock."""

    def __init__(self, name, addr):
        super().__init__(name)
        self.addr = addr

    async def body(self):
        for write in (True, False):
            item = ApbItem(write=write, addr=self.addr, data=0xFFFFFFFF, strb=0xF if write else 0)
            await self.start_item(item)
            await self.finish_item(item)


def field_value(rng, field):
    """Field constraint: the two corners get as much weight as everything else."""
    pick = rng.choice(["zero", "max", "any", "any"])
    return {"zero": 0, "max": field.top, "any": rng.randrange(field.top + 1)}[pick]


class RandomSeq(uvm_sequence):
    """Constrained random transfers.

    constrained=False keeps the same choice of addresses but uses plain random
    data and strobes. It is the baseline the coverage figure compares against.
    """

    def __init__(self, name, model, count, rng, constrained, log):
        super().__init__(name)
        self.model, self.count, self.rng = model, count, rng
        self.constrained, self.log = constrained, log
        self.last_addr = None

    def address(self):
        rng, offsets = self.rng, list(self.model.regs)
        if self.last_addr is not None and rng.random() < 0.25:
            return self.last_addr  # stay on one register: write then read it
        kind = rng.choices(["legal", "unaligned", "hole"], weights=[85, 7, 8])[0]
        if kind == "legal":
            return rng.choice(offsets)
        if kind == "unaligned":
            return rng.choice(offsets) + rng.randrange(1, 4)
        # An aligned address with no register, often one address bit away from a real one.
        near = [o ^ (1 << bit) for o in offsets for bit in range(2, self.model.addr_width)]
        anywhere = list(range(0, 1 << self.model.addr_width, 4))
        return rng.choice([a for a in rng.choice([near, anywhere]) if a not in offsets])

    def data(self, addr):
        rng = self.rng
        word = rng.getrandbits(32)  # bits with no field stay random
        if self.constrained and addr in self.model.regs:
            for f in self.model.regs[addr].fields:
                word = (word & ~f.mask) | (field_value(rng, f) << f.lsb)
        return word

    def next_item(self):
        rng = self.rng
        addr = self.address()
        self.last_addr = addr
        write = rng.random() < 0.5
        strb = 0  # APB: PSTRB must be 0 on a read
        if write:
            strb = 0xF if self.constrained and rng.random() < 0.5 else rng.getrandbits(4)
        idle = 0 if rng.random() < 0.7 else rng.randrange(1, 4)
        # On a read PWDATA is junk. The block must not use it.
        return ApbItem(write=write, addr=addr, data=self.data(addr), strb=strb, idle=idle)

    async def body(self):
        for _ in range(self.count):
            if self.log.aborted:  # the bus hung: no point in going on
                break
            item = self.next_item()
            await self.start_item(item)
            await self.finish_item(item)


class ApbDriver(uvm_driver):
    """Turns items into pin wiggles: SETUP, then ACCESS until PREADY."""

    def build_phase(self):
        super().build_phase()
        self.cfg = ConfigDB().get(self, "", "cfg")
        self.dut = self.cfg.dut

    def idle_pins(self):
        """Not selected. The other lines carry junk, as on a shared bus."""
        rng, dut = self.cfg.idle_rng, self.dut
        dut.psel.value = 0
        dut.penable.value = rng.getrandbits(1)  # PENABLE is shared between peripherals
        dut.pwrite.value = rng.getrandbits(1)  # 0 half the time: then no control line is high
        dut.paddr.value = rng.choice(list(self.cfg.model.regs))
        dut.pwdata.value = rng.getrandbits(32)
        dut.pstrb.value = 0xF

    async def setup_phase(self, item):
        dut = self.dut
        dut.psel.value = 1
        dut.penable.value = 0
        dut.pwrite.value = int(item.write)
        dut.paddr.value = item.addr
        dut.pwdata.value = item.data
        dut.pstrb.value = item.strb
        await FallingEdge(dut.clk)

    async def access_phase(self, item):
        dut = self.dut
        dut.penable.value = 1
        for _ in range(ACCESS_LIMIT):
            await Timer(SAMPLE_NS, unit="ns")
            ready = dut.pready.value.is_resolvable and int(dut.pready.value) == 1
            await FallingEdge(dut.clk)  # the rising edge in between ended this clock
            if ready:
                return
        self.cfg.log.fail("access-timeout", f"no PREADY after {ACCESS_LIMIT} clocks")
        self.cfg.log.aborted = True

    async def run_phase(self):
        while True:
            item = await self.seq_item_port.get_next_item()
            for _ in range(item.idle):
                self.idle_pins()
                await FallingEdge(self.dut.clk)
            await self.setup_phase(item)
            await self.access_phase(item)
            self.idle_pins()  # the next item overwrites this if it has no idle clocks
            self.seq_item_port.item_done()


@dataclass
class Cycle:
    """Everything on the pins in one clock. None means X or Z."""

    psel: int
    penable: int
    pwrite: int
    paddr: int
    pwdata: int
    pstrb: int
    prdata: int
    pready: int
    pslverr: int
    hw: dict  # the block's hardware side ports by name
    finished: int = 0  # transfers finished so far, counting this one
    idle_before: int = 0  # unselected clocks since the previous transfer

    @property
    def phase(self):
        if not self.psel:
            return "idle"
        return "access" if self.penable else "setup"

    @property
    def done(self):
        """This clock finishes a transfer."""
        return self.phase == "access" and self.pready == 1

    @property
    def transfer(self):
        """Number of the transfer this clock belongs to, counting from 1."""
        return self.finished if self.done else self.finished + 1


class ApbMonitor(uvm_monitor):
    """Only watches. Sends one Cycle per clock to whoever is connected."""

    def build_phase(self):
        self.cfg = ConfigDB().get(self, "", "cfg")
        self.ap = uvm_analysis_port("ap", self)

    async def run_phase(self):
        dut = self.cfg.dut

        def read(name):
            value = getattr(dut, name).value
            return int(value) if value.is_resolvable else None

        pins = ["psel", "penable", "pwrite", "paddr", "pwdata", "pstrb",
                "prdata", "pready", "pslverr"]
        finished, idle = 0, 0
        while True:
            await FallingEdge(dut.clk)
            await Timer(SAMPLE_NS, unit="ns")
            if not read("rst_n"):
                continue
            cycle = Cycle(*[read(p) for p in pins], hw={p: read(p) for p in self.cfg.hw_ports})
            cycle.idle_before = idle
            if not cycle.psel:
                idle += 1
            if cycle.done:
                finished += 1
                idle = 0
            cycle.finished = finished
            self.cfg.log.finished, self.cfg.log.transfer = finished, cycle.transfer
            self.ap.write(cycle)
