"""Pick an SRAM macro for a memory and write the Verilog that wires it up.

The macros in macros.toml are MADE UP. See README.md.
"""
import argparse
import sys
import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).parent
WARNING = "MADE-UP MACROS: not from a foundry or a memory compiler. Do not use for a chip."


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

    def __post_init__(self):
        if min(self.depth, self.width, self.max_ps) < 1:
            raise ValueError("depth, width and the speed limit must be positive")
        if self.ports not in ("1rw", "1r1w"):
            raise ValueError(f"ports must be 1rw or 1r1w, not {self.ports}")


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
    macros = [Macro(**entry) for entry in data["macro"]]
    for m in macros:
        if m.ports not in ("1rw", "1r1w"):
            raise ValueError(f"{m.name}: unknown ports {m.ports}")
        if min(m.width, m.area, m.access_ps) < 1:
            raise ValueError(f"{m.name}: width, area and access_ps must be positive")
        # A power of two lets the low address bits go to the macro and the
        # high bits pick the bank.
        if m.depth < 2 or m.depth & (m.depth - 1):
            raise ValueError(f"{m.name}: depth must be a power of two")
    if len({m.name for m in macros}) != len(macros):
        raise ValueError("two macros have the same name")
    return macros, data["mux_level_ps"]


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
             f"at most {spec.max_ps / 1000:.3f} ns", "",
             f"{'macro':<18}{'rows x cols':>12}{'area':>8}{'ns':>8}{'wasted bits':>13}  result"]
    for c in candidates:
        if c is best:
            result = "CHOSEN: smallest area that fits"
        elif c.problems:
            result = "rejected: " + ", ".join(c.problems)
        elif c.area == best.area:
            result = "rejected: same area, lost the tie break"
        else:
            result = "rejected: larger area"
        lines.append(f"{c.macro.name:<18}{f'{c.rows} x {c.cols}':>12}{c.area:>8}"
                     f"{c.delay_ps / 1000:>8.3f}{c.wasted_bits:>13}  {result}")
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
    if rows == 1:
        out.append(f"  assign rdata = bank0_rdata[{spec.width - 1}:0];")
    else:
        # Read data arrives a clock after the address, so the bank number must wait too.
        out += [f"  reg [{high - low}:0] read_bank;",
                f"  always @(posedge clk) if ({read}) read_bank <= {raddr}[{high}:{low}];",
                "  assign rdata ="]
        out += [f"    read_bank == {r} ? bank{r}_rdata[{spec.width - 1}:0] :" for r in range(rows)]
        out.append(f"    {spec.width}'d0;  // no such bank")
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
    """Decimal, not float, so that a limit of 0.73 ns is exactly 730 ps."""
    try:
        return int(Decimal(text) * 1000)
    except (InvalidOperation, ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"not a time in ns: {text}") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depth", type=int, required=True, help="words")
    parser.add_argument("--width", type=int, required=True, help="bits in a word")
    parser.add_argument("--ports", required=True, help="1rw or 1r1w")
    parser.add_argument("--max-ns", type=ns_to_ps, required=True, help="slowest allowed read")
    parser.add_argument("--macros", default=HERE / "macros.toml")
    parser.add_argument("--out", type=Path, help="folder for the Verilog")
    args = parser.parse_args(argv)
    try:
        spec = Spec(args.depth, args.width, args.ports, args.max_ns)
        macros, mux_level_ps = load_macros(args.macros)
    except (ValueError, KeyError, TypeError, OSError) as problem:
        parser.error(str(problem))  # exit code 2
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
