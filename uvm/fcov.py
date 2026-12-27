"""Functional coverage: a fixed list of things the test should have done.

The bins are built from the register map before the run starts, so the total does
not depend on what happens in the run.
"""
from pyuvm import ConfigDB, uvm_subscriber

from regmodel import byte_mask


def values_of(field):
    """Corner bins. A one bit field has no middle."""
    return ["zero", "max"] + (["mid"] if field.width > 1 else [])


def kind_of(field, value):
    return "zero" if value == 0 else "max" if value == field.top else "mid"


def make_bins(model):
    bins = []
    for reg in model.regs.values():
        bins += [("access", f"{op} {reg.name}") for op in ("read", "write")]
        for f in reg.fields:
            bins += [("field read", f"{reg.name}.{f.name} {v}") for v in values_of(f)]
            if f.access != "ro":
                bins += [("field write", f"{reg.name}.{f.name} {v}") for v in values_of(f)]
            if f.access == "w1c":
                bins += [("w1c", f"{reg.name}.{f.name} {what}")
                         for what in ("set by hardware", "cleared by software",
                                      "set and clear on one clock")]
        if any(f.access != "ro" for f in reg.fields):
            bins.append(("back to back", f"write then read {reg.name}"))
    bins += [("back to back", f"{a} then {b}") for a in ("read", "write") for b in ("read", "write")]
    bins += [("strobe", f"write with PSTRB {s:04b}") for s in range(16)]
    bins += [("illegal", f"{op} {why} address")
             for op in ("read", "write") for why in ("unaligned", "unused")]
    return bins


class Coverage(uvm_subscriber):
    def build_phase(self):
        self.model = ConfigDB().get(self, "", "cfg").model
        self.bins = make_bins(self.model)
        self.first_hit = {}  # bin -> number of the transfer that hit it first
        self.previous = None  # the last finished transfer
        self.closed = False  # set when the random part is over

    def hit(self, group, name, number):
        assert (group, name) in self.bins, f"unknown coverage bin {group}: {name}"
        self.first_hit.setdefault((group, name), number)

    def write(self, c):
        if self.closed:
            return
        self.sample_w1c(c)
        if not c.done:
            return
        number, op = c.transfer, "write" if c.pwrite else "read"
        reg = self.model.regs.get(c.paddr)

        if self.previous is not None and c.idle_before == 0:
            before = "write" if self.previous.pwrite else "read"
            self.hit("back to back", f"{before} then {op}", number)
            if (reg and before == "write" and op == "read" and self.previous.paddr == c.paddr
                    and ("back to back", f"write then read {reg.name}") in self.bins):
                self.hit("back to back", f"write then read {reg.name}", number)
        self.previous = c

        if reg is None:
            why = "unaligned" if c.paddr % 4 else "unused"
            self.hit("illegal", f"{op} {why} address", number)
            return
        self.hit("access", f"{op} {reg.name}", number)

        if c.pwrite:
            self.hit("strobe", f"write with PSTRB {c.pstrb:04b}", number)
            for f in reg.fields:
                # The value counts only if every byte of the field was enabled.
                if f.access != "ro" and byte_mask(c.pstrb) & f.mask == f.mask:
                    value = kind_of(f, f.of(c.pwdata))
                    self.hit("field write", f"{reg.name}.{f.name} {value}", number)
        elif c.prdata is not None:
            for f in reg.fields:  # what the block actually returned
                self.hit("field read", f"{reg.name}.{f.name} {kind_of(f, f.of(c.prdata))}", number)

    def sample_w1c(self, c):
        number = c.transfer
        for offset, reg in self.model.regs.items():
            for f in reg.fields:
                if f.access != "w1c":
                    continue
                port, name = f"{reg.name}_{f.name}", f"{reg.name}.{f.name}"
                sets, stored = c.hw[f"{port}_set_i"], c.hw[f"{port}_o"]
                if stored is None:
                    continue
                clears = 0
                if c.done and c.pwrite and c.paddr == offset:
                    clears = f.of(c.pwdata & byte_mask(c.pstrb))
                if sets & ~stored:
                    self.hit("w1c", f"{name} set by hardware", number)
                if clears & stored:
                    self.hit("w1c", f"{name} cleared by software", number)
                if clears & sets:
                    self.hit("w1c", f"{name} set and clear on one clock", number)

    def report(self):
        groups = {}
        for group, name in self.bins:
            hit, total = groups.get(group, (0, 0))
            groups[group] = (hit + ((group, name) in self.first_hit), total + 1)
        return {
            "total": len(self.bins),
            "hit": len(self.first_hit),
            "groups": groups,
            "missed": [f"{g}: {n}" for g, n in self.bins if (g, n) not in self.first_hit],
            "first_hit": sorted(self.first_hit.values()),
        }
