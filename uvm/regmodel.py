"""The testbench's own idea of the registers.

It reads the TOML map itself and shares no code with the generator, so a mistake
in regforge's rules cannot also be hiding in the expected values.
"""
import tomllib
from dataclasses import dataclass


@dataclass
class Field:
    name: str
    lsb: int
    width: int
    access: str  # "rw", "ro" or "w1c"
    reset: int

    @property
    def top(self):
        """Largest value the field can hold."""
        return (1 << self.width) - 1

    @property
    def mask(self):
        return self.top << self.lsb

    def of(self, word):
        """This field's value inside a 32 bit word."""
        return (word >> self.lsb) & self.top


@dataclass
class Register:
    name: str
    offset: int
    fields: list

    def mask(self, access):
        return sum(f.mask for f in self.fields if f.access == access)


def byte_mask(strb):
    """PSTRB has one bit per byte. Stretch it to one bit per data bit."""
    return sum(0xFF << (8 * i) for i in range(4) if strb >> i & 1)


class RegModel:
    def __init__(self, map_file):
        with open(map_file, "rb") as handle:
            data = tomllib.load(handle)
        self.name = data["block"]["name"].lower()
        self.addr_width = data["block"]["addr_width"]
        self.regs = {}  # offset -> Register
        for entry in data["register"]:
            fields = []
            for f in entry["field"]:
                msb, _, lsb = str(f["bits"]).partition(":")
                lsb = int(lsb or msb)
                fields.append(Field(f["name"].lower(), lsb, int(msb) - lsb + 1,
                                    f["access"], f.get("reset", 0)))
            reg = Register(entry["name"].lower(), entry["offset"], fields)
            self.regs[reg.offset] = reg
        self.reset()

    def reset(self):
        # stored: rw and w1c bits, kept in the block. ro: bits the hardware drives in.
        self.stored = {o: sum(f.reset << f.lsb for f in r.fields) for o, r in self.regs.items()}
        self.ro = {o: 0 for o in self.regs}

    def read(self, addr):
        if addr not in self.regs:
            return 0
        return self.stored[addr] | self.ro[addr]

    def write(self, addr, data, strb):
        if addr not in self.regs:
            return
        reg, lanes = self.regs[addr], byte_mask(strb)
        rw = reg.mask("rw") & lanes
        self.stored[addr] = (self.stored[addr] & ~rw) | (data & rw)
        self.stored[addr] &= ~(data & lanes & reg.mask("w1c"))  # writing 1 clears

    def hardware_set(self, addr, bits):
        """w1c bits set by hardware. Call after write(): set wins over clear."""
        self.stored[addr] |= bits
