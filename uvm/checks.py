"""The checks: an APB protocol checker and a scoreboard."""
from pyuvm import ConfigDB, uvm_subscriber

# Every check by name. bugs.py fails unless each one has been seen to fire.
CHECKS = {
    "setup-then-access": "SETUP is followed by ACCESS, and ACCESS only follows SETUP",
    "stable-in-access": "PADDR, PWRITE, PWDATA and PSTRB hold from SETUP to the end",
    "pstrb-zero-on-read": "PSTRB is 0 on reads",
    "pready-high": "PREADY is 1 in ACCESS (this block has no wait states)",
    "access-timeout": "a transfer finishes",
    "pslverr-only-in-access": "PSLVERR is 0 outside ACCESS",
    "no-x": "PRDATA, PREADY, PSLVERR and hardware outputs are never X or Z",
    "slverr": "PSLVERR is 1 exactly for an address with no register",
    "read-data": "PRDATA matches the register model",
    "hw-outputs": "the block's hardware outputs match the register model, every clock",
}


class CheckLog:
    """Counts failures by check name and keeps the first message of each."""

    def __init__(self):
        self.count, self.first = {}, {}
        # Both are kept up to date by the monitor.
        self.transfer = 1  # the transfer on the bus now, counting from 1
        self.finished = 0  # transfers that reached PREADY
        self.aborted = False

    def fail(self, check, message):
        assert check in CHECKS
        self.count[check] = self.count.get(check, 0) + 1
        self.first.setdefault(check, {"transfer": self.transfer, "message": message})

    def report(self):
        return {name: {"failures": self.count[name], **self.first[name]}
                for name in CHECKS if name in self.count}


class ProtocolChecker(uvm_subscriber):
    """Rules about the bus alone. It knows nothing about registers."""

    def build_phase(self):
        self.log = ConfigDB().get(self, "", "cfg").log
        self.setup = None  # the SETUP clock of the transfer in progress

    def write(self, c):
        log = self.log
        for name in ("pready", "pslverr", "prdata"):
            if getattr(c, name) is None:
                log.fail("no-x", f"{name} is X")

        if c.phase == "access":
            if self.setup is None:
                log.fail("setup-then-access", "ACCESS without a SETUP before it")
            else:
                for name in ("paddr", "pwrite", "pwdata", "pstrb"):
                    before, now = getattr(self.setup, name), getattr(c, name)
                    if now != before:
                        log.fail("stable-in-access", f"{name} moved from {before:#x} to {now:#x}")
            if c.pready != 1:
                log.fail("pready-high", "PREADY low in ACCESS")
        else:
            if self.setup is not None:
                log.fail("setup-then-access", f"transfer dropped: {c.phase} came before PREADY")
            if c.pslverr:
                log.fail("pslverr-only-in-access", f"PSLVERR high in {c.phase}")

        if c.phase != "idle" and not c.pwrite and c.pstrb:
            log.fail("pstrb-zero-on-read", f"PSTRB {c.pstrb:#x} on a read")

        # A SETUP stays "in progress" through ACCESS clocks until PREADY.
        if c.phase == "setup":
            self.setup = c
        elif c.phase == "idle" or c.done:
            self.setup = None


class Scoreboard(uvm_subscriber):
    """Compares the block with the register model, clock by clock."""

    def build_phase(self):
        cfg = ConfigDB().get(self, "", "cfg")
        self.log, self.model = cfg.log, cfg.model

    def write(self, c):
        model, log = self.model, self.log

        # 1. Outputs show what was stored on earlier clock edges.
        for offset, reg in model.regs.items():
            for f in reg.fields:
                if f.access == "ro":
                    continue
                port = f"{reg.name}_{f.name}_o"
                got, want = c.hw[port], f.of(model.stored[offset])
                if got is None:
                    log.fail("no-x", f"{port} is X")
                elif got != want:
                    log.fail("hw-outputs", f"{port} is {got:#x}, model says {want:#x}")

        # 2. Read data is combinational, so take the hardware inputs of this clock.
        for offset, reg in model.regs.items():
            model.ro[offset] = sum(c.hw[f"{reg.name}_{f.name}_i"] << f.lsb
                                   for f in reg.fields if f.access == "ro")

        # 3. A finishing transfer: check the answer.
        if c.done:
            want_err = int(c.paddr not in model.regs)
            if c.pslverr is not None and c.pslverr != want_err:
                log.fail("slverr", f"PSLVERR {c.pslverr} at address {c.paddr:#x}, want {want_err}")
            want = model.read(c.paddr)
            if not c.pwrite and c.prdata is not None and c.prdata != want:
                log.fail("read-data", f"read {c.paddr:#x} gave {c.prdata:#010x}, want {want:#010x}")

        # 4. The rising edge: software write first, then hardware set, so set wins.
        if c.done and c.pwrite:
            model.write(c.paddr, c.pwdata, c.pstrb)
        for offset, reg in model.regs.items():
            for f in reg.fields:
                if f.access == "w1c":
                    model.hardware_set(offset, c.hw[f"{reg.name}_{f.name}_set_i"] << f.lsb)
