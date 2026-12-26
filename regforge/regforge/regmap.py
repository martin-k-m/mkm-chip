"""Read a register map and check it. The generators trust whatever passes here."""
import re
import tomllib
from dataclasses import dataclass

ACCESS = ("rw", "ro", "w1c")  # read/write, read only, write 1 to clear
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


class MapError(ValueError):
    pass


@dataclass
class Field:
    name: str
    msb: int
    lsb: int
    access: str
    reset: int

    @property
    def width(self):
        return self.msb - self.lsb + 1

    @property
    def mask(self):
        return ((1 << self.width) - 1) << self.lsb

    @property
    def sel(self):
        """Verilog bit select for this field inside a 32 bit word."""
        return f"[{self.msb}:{self.lsb}]" if self.width > 1 else f"[{self.lsb}]"


@dataclass
class Register:
    name: str
    offset: int
    fields: list

    def fields_of(self, *access):
        return [f for f in self.fields if f.access in access]

    def mask(self, *access):
        return sum(f.mask for f in self.fields_of(*access))  # fields never overlap

    @property
    def reset(self):
        return sum(f.reset << f.lsb for f in self.fields)


@dataclass
class Block:
    name: str
    addr_width: int
    registers: list

    def hw_ports(self):
        """(direction, width, name, register, field) for every hardware side port."""
        ends = {"rw": [("output", "o")], "ro": [("input", "i")],
                "w1c": [("input", "set_i"), ("output", "o")]}
        return [(d, f.width, f"{r.name}_{f.name}_{end}", r, f)
                for r in self.registers for f in r.fields for d, end in ends[f.access]]


def _need(ok, message):
    if not ok:
        raise MapError(message)


def _table(table, required, optional, where):
    _need(isinstance(table, dict), f"{where}: expected a table")
    # Unknown keys are errors, so a typo such as "acess" cannot pass silently.
    unknown = set(table) - required - optional
    _need(not unknown, f"{where}: unknown key {sorted(unknown)}")
    missing = required - set(table)
    _need(not missing, f"{where}: missing key {sorted(missing)}")
    return table


def _name(value, where):
    _need(isinstance(value, str) and NAME.fullmatch(value), f"{where}: bad name {value!r}")
    return value.lower()


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _field(table, where):
    _table(table, {"name", "bits", "access"}, {"reset"}, where)
    name = _name(table["name"], where)
    where = f"{where}.{name}"
    bits = re.fullmatch(r"(\d+)(?::(\d+))?", str(table["bits"]))
    _need(bits, f"{where}: bits must look like \"3\" or \"7:4\"")
    msb, lsb = int(bits[1]), int(bits[2] or bits[1])
    _need(lsb <= msb <= 31, f"{where}: bits must be high:low inside 31:0")
    access, reset = table["access"], table.get("reset", 0)
    _need(access in ACCESS, f"{where}: access must be one of {ACCESS}")
    _need(_int(reset) and 0 <= reset < 1 << (msb - lsb + 1), f"{where}: reset does not fit")
    _need(access != "ro" or "reset" not in table, f"{where}: hardware owns a ro field, no reset")
    return Field(name, msb, lsb, access, reset)


def parse(data):
    """Turn the dictionary read from TOML into a checked Block."""
    _table(data, {"block", "register"}, set(), "file")
    head = _table(data["block"], {"name", "addr_width"}, set(), "block")
    addr_width = head["addr_width"]
    _need(_int(addr_width) and 3 <= addr_width <= 16, "block: addr_width must be 3 to 16")
    _need(isinstance(data["register"], list) and data["register"], "file: no registers")
    registers = []
    for entry in data["register"]:
        _table(entry, {"name", "offset", "field"}, set(), "register")
        name, offset = _name(entry["name"], "register"), entry["offset"]
        _need(_int(offset) and offset % 4 == 0 and 0 <= offset < 1 << addr_width,
              f"{name}: offset must be a multiple of 4 that fits in addr_width")
        _need(isinstance(entry["field"], list) and entry["field"], f"{name}: no fields")
        fields, used = [], 0
        for table in entry["field"]:
            field = _field(table, name)
            _need(not used & field.mask, f"{name}.{field.name}: overlaps another field")
            _need(field.name not in [f.name for f in fields], f"{name}: field used twice")
            used |= field.mask
            fields.append(field)
        _need(name not in [r.name for r in registers], f"{name}: register used twice")
        _need(offset not in [r.offset for r in registers], f"{name}: offset used twice")
        registers.append(Register(name, offset, fields))
    block = Block(_name(head["name"], "block"), addr_width, registers)
    # Register "a_b" field "c" and register "a" field "b_c" would make the same port.
    names = [port[2] for port in block.hw_ports()]
    names += [f"{kind}_{r.name}" for r in registers for kind in ("hit", "clr")]
    twice = sorted({n for n in names if names.count(n) > 1})
    _need(not twice, f"two things would get the same Verilog name: {twice}")
    # The ports may differ (_o and _i) while the C macros, which have no direction, do not.
    names = [f"{r.name}_{f.name}" for r in registers for f in r.fields]
    twice = sorted({n for n in names if names.count(n) > 1})
    _need(not twice, f"two fields would get the same C macro: {twice}")
    return block


def load(path):
    with open(path, "rb") as handle:
        return parse(tomllib.load(handle))
