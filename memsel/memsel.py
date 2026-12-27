"""Pick an SRAM macro for a memory and write the Verilog that wires it up.

The macros in macros.toml are MADE UP. See README.md.
"""
import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).parent
WARNING = "MADE-UP MACROS: not from a foundry or a memory compiler. Do not use for a chip."
MAX_DEPTH, MAX_WIDTH, MAX_PS = 65536, 1024, 1_000_000


@dataclass(frozen=True)
class Macro:
    name: str
    ports: str
    depth: int
    width: int
    area: int
    access_ps: int


@dataclass(frozen=True)
class Spec:
    """The memory that was asked for."""
    depth: int
    width: int
    ports: str
    max_ps: int


@dataclass(frozen=True)
class Candidate:
    """One macro type, repeated until it covers the memory."""
    macro: Macro
    rows: int
    cols: int
    area: int
    delay_ps: int
    wasted_bits: int
    problems: tuple


def load_macros(path):
    data = tomllib.loads(Path(path).read_text())
    entries, fields = data.get("macro"), list(Macro.__annotations__)
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{path}: no [[macro]] entries")
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != set(fields):
            raise ValueError(f"{path}: each [[macro]] needs exactly {', '.join(fields)}")
    return [Macro(**entry) for entry in entries], data.get("mux_level_ps")


def whole(what, value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{what} must be a whole number from {low} to {high}, not {value!r}")


def validate(spec, macros, mux_level_ps):
    """Every rule for the input is here. The first broken rule raises ValueError."""
    whole("speed limit in ps", spec.max_ps, 1, MAX_PS)
    whole("mux_level_ps", mux_level_ps, 0, MAX_PS)
    for name, item in [("memory", spec)] + [(f"macro {m.name!r}", m) for m in macros]:
        whole(f"{name}: depth", item.depth, 1, MAX_DEPTH)
        whole(f"{name}: width", item.width, 1, MAX_WIDTH)
        if item.ports not in ("1rw", "1r1w"):
            raise ValueError(f"{name}: ports must be 1rw or 1r1w, not {item.ports!r}")
    for m in macros:
        whole(f"macro {m.name!r}: area", m.area, 1, 10**9)
        whole(f"macro {m.name!r}: access_ps", m.access_ps, 1, MAX_PS)
        # The name goes into the Verilog and into a file name. The prefix keeps
        # it apart from Verilog keywords, and from real macros.
        if not re.fullmatch("fake_[A-Za-z0-9_]+", str(m.name)):
            raise ValueError(f"macro {m.name!r}: the name must be fake_ and then "
                             "only letters, digits or _")
        # A power of two lets the low address bits go to the macro and the
        # high bits pick the bank.
        if m.depth < 2 or m.depth & (m.depth - 1):
            raise ValueError(f"macro {m.name!r}: depth must be a power of two, 2 or more")
    if len({m.name for m in macros}) != len(macros):
        raise ValueError("two macros have the same name")


def address_bits(depth):
    """Bits needed to count from 0 to depth - 1. At least one."""
    return max(1, (depth - 1).bit_length())


def tiling(depth, width, macro_depth, macro_width):
    """Return (rows, cols): macros stacked for depth, and side by side for width."""
    rows = (depth + macro_depth - 1) // macro_depth
    cols = (width + macro_width - 1) // macro_width
    return rows, cols


def evaluate(spec, macro, mux_level_ps):
    rows, cols = tiling(spec.depth, spec.width, macro.depth, macro.width)
    mux_levels = (rows - 1).bit_length()  # 1 row: 0, 2 rows: 1, 3 or 4 rows: 2
    delay_ps = macro.access_ps + mux_levels * mux_level_ps
    stored_bits = rows * cols * macro.depth * macro.width
    problems = []
    if macro.ports != spec.ports:
        problems.append("wrong ports")
    if delay_ps > spec.max_ps:
        problems.append("too slow")
    return Candidate(macro, rows, cols, rows * cols * macro.area, delay_ps,
                     stored_bits - spec.depth * spec.width, tuple(problems))


def choose(candidates):
    """Smallest area. On a tie: faster, then fewer macros, then name."""
    good = [c for c in candidates if not c.problems]
    return min(good, default=None, key=lambda c: (
        c.area, c.delay_ps, c.rows * c.cols, c.macro.name))


def report(spec, candidates, best):
    lines = [WARNING,
             f"Need: {spec.depth} words x {spec.width} bits, {spec.ports}, "
             f"at most {spec.max_ps / 1000:.3f} ns", ""]
    table = [("macro", "rows x cols", "area", "ns", "wasted bits", "result")]
    for c in candidates:
        if c is best:
            result = "CHOSEN: smallest area that fits"
        elif c.problems:
            result = "rejected: " + ", ".join(c.problems)
        elif c.area == best.area:
            result = "rejected: same area, lost the tie break"
        else:
            result = "rejected: larger area"
        table.append((c.macro.name, f"{c.rows} x {c.cols}", str(c.area),
                      f"{c.delay_ps / 1000:.3f}", str(c.wasted_bits), result))
    # A column grows when a value needs it, so two numbers never touch.
    name, *numbers = [max(least, 1 + max(len(row[i]) for row in table))
                      for i, least in enumerate((18, 12, 8, 8, 13))]
    for row in table:
        cells = "".join(f"{text:>{width}}" for text, width in zip(row[1:5], numbers))
        lines.append(f"{row[0]:<{name}}{cells}  {row[5]}")
    return "\n".join(lines)


def port_list(ports, depth, width):
    """The same port names are used for the wrapper and for the macros."""
    a, d = f"[{address_bits(depth) - 1}:0]", f"[{width - 1}:0]"
    if ports == "1rw":
        names = ["input clk", "input en", "input we", f"input {a} addr", f"input {d} wdata"]
    else:
        names = ["input clk", "input we", f"input {a} waddr", f"input {d} wdata",
                 "input re", f"input {a} raddr"]
    return names, f"{d} rdata"


def wrapper_name(spec):
    return f"mem_{spec.depth}x{spec.width}_{spec.ports}"


def emit_wrapper(spec, best):
    m, rows, cols = best.macro, best.rows, best.cols
    inputs, output = port_list(spec.ports, spec.depth, spec.width)
    high, low = address_bits(spec.depth) - 1, address_bits(m.depth)
    raddr, read = ("addr", "en && !we") if spec.ports == "1rw" else ("raddr", "re")
    padded = cols * m.width

    def picks(address, row):  # true when the address is in this row (bank)
        return f" && {address}[{high}:{low}] == {row}" if rows > 1 else ""

    out = [f"// {WARNING}", f"// {rows} x {cols} of {m.name}. Read data comes one clock later.",
           f"module {wrapper_name(spec)} (",
           "  " + ",\n  ".join(inputs + [f"output {output}"]), ");",
           f"  wire [{padded - 1}:0] wdata_padded = wdata;  // spare high bits are 0"]
    for address in ["addr"] if spec.ports == "1rw" else ["waddr", "raddr"]:
        out.append(f"  wire [{low - 1}:0] {address}_low = {address};  // address inside a macro")
    for r in range(rows):
        out.append(f"  wire [{padded - 1}:0] bank{r}_rdata;")
        for c in range(cols):
            bits = f"[{(c + 1) * m.width - 1}:{c * m.width}]"
            if spec.ports == "1rw":
                pins = f".en(en{picks('addr', r)}), .we(we), .addr(addr_low)"
            else:
                pins = (f".we(we{picks('waddr', r)}), .waddr(waddr_low),\n"
                        f"    .re(re{picks('raddr', r)}), .raddr(raddr_low)")
            out.append(f"  {m.name} bank{r}_col{c} (.clk(clk), {pins},\n"
                       f"    .wdata(wdata_padded{bits}), .rdata(bank{r}_rdata{bits}));")
    if rows > 1:
        # Read data arrives a clock after the address, so the bank number must wait too.
        out += [f"  reg [{high - low}:0] read_bank;",
                f"  always @(posedge clk) if ({read}) read_bank <= {raddr}[{high}:{low}];"]
    # The read mux is a tree. Bit 0 of the bank number picks one of each pair, bit 1
    # picks one of each pair of results, and so on. A bank that does not exist reads 0.
    words = [f"bank{r}_rdata[{spec.width - 1}:0]" for r in range(rows)]
    for level in range((rows - 1).bit_length()):
        if len(words) % 2:
            words.append(f"{spec.width}'d0")
        pairs = list(zip(words[0::2], words[1::2]))
        words = [f"mux{level}_{i}" for i in range(len(pairs))]
        for name, (if_0, if_1) in zip(words, pairs):
            out.append(f"  wire [{spec.width - 1}:0] {name} = read_bank[{level}] ? {if_1} : {if_0};")
    out.append(f"  assign rdata = {words[0]};")
    return "\n".join(out + ["endmodule", ""])


def emit_model(m):
    inputs, output = port_list(m.ports, m.depth, m.width)
    if m.ports == "1rw":
        body = ["if (en && we) mem[addr] <= wdata;", "if (en && !we) rdata <= mem[addr];"]
    else:  # "<=" reads the old word when both ports use one address
        body = ["if (we) mem[waddr] <= wdata;", "if (re) rdata <= mem[raddr];"]
    return "\n".join([
        f"// {WARNING}", "// SIMULATION ONLY: a stand-in for the macro. Do not synthesize.",
        f"module {m.name} (", "  " + ",\n  ".join(inputs + [f"output reg {output}"]), ");",
        f"  reg [{m.width - 1}:0] mem [0:{m.depth - 1}];", "  always @(posedge clk) begin",
        *["    " + line for line in body], "  end", "endmodule", ""])


def ns_to_ps(text):
    """Decimal is exact. With float, 1.001 ns would become 1000 ps, not 1001."""
    try:
        ns = Decimal(text)
        # Checked first: int() of 1e100000000 never ends. Below 1 ps would be 0 ps.
        if Decimal("0.001") <= ns <= MAX_PS // 1000:
            return int(ns * 1000)
    except InvalidOperation:
        pass
    raise argparse.ArgumentTypeError(f"must be a time from 0.001 to {MAX_PS // 1000} ns")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depth", type=int, required=True, help="words")
    parser.add_argument("--width", type=int, required=True, help="bits in a word")
    parser.add_argument("--ports", required=True, help="1rw or 1r1w")
    parser.add_argument("--max-ns", type=ns_to_ps, required=True, help="slowest allowed read")
    parser.add_argument("--macros", default=HERE / "macros.toml")
    parser.add_argument("--out", type=Path, help="folder for the Verilog")
    args = parser.parse_args(argv)
    spec = Spec(args.depth, args.width, args.ports, args.max_ns)
    try:
        macros, mux_level_ps = load_macros(args.macros)
        validate(spec, macros, mux_level_ps)
        candidates = [evaluate(spec, m, mux_level_ps) for m in macros]
        best = choose(candidates)
        print(report(spec, candidates, best))
        if best is None:
            print("error: no macro fits. Allow more time or add a macro.", file=sys.stderr)
            return 1
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / f"{wrapper_name(spec)}.v").write_text(emit_wrapper(spec, best))
            (args.out / f"{best.macro.name}_sim.v").write_text(emit_model(best.macro))
    except (ValueError, OSError) as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
