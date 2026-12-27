"""Write the properties of the APB block, for the formal proof in scripts/formal.py.

The properties come from the register map only. They look at the block from outside, at
its pins. Nothing here reads the generated register block or bridge.

Every property is one wire, <name>_ok, that must be 1 in every clock. With it comes
<name>_case: 1 in a clock where the property has something real to check.
"""
from . import apb
from .rtl import vrange


def spread(reg, access, end):
    """Verilog for a 32 bit word with the ports of these fields in place, and 0 elsewhere."""
    parts, high = [], 31
    for f in sorted(reg.fields_of(*access), key=lambda f: -f.lsb):
        if high > f.msb:
            parts.append(f"{high - f.msb}'h0")
        parts.append(f"{reg.name}_{f.name}_{end}")
        high = f.lsb - 1
    if high >= 0:
        parts.append(f"{high + 1}'h0")
    return "{" + ", ".join(parts) + "}"


def properties(block):
    """[(name, what must hold, when it is a real case)], both as Verilog expressions.

    x_was is x in the clock before. Each register r has 32 bit words r_<name>_...: now (its
    stored fields), was (one clock ago), sets and clears (w1c, one clock ago), hw (ro inputs).
    """
    mapped = " || ".join(f"at_{r.name}" for r in block.registers)
    props = [
        ("pready", "!access || pready", "access"),
        ("pslverr", f"pslverr == (access && !({mapped}))", f"access && !({mapped})"),
        ("unmapped_read", f"!(access && !pwrite && !({mapped})) || prdata == 32'h0",
         f"access && !pwrite && !({mapped})"),
    ]
    quiet = []
    for r in block.registers:
        n, word = r.name, f"r_{r.name}"
        rw, w1c = f"32'h{r.mask('rw'):08x}", f"32'h{r.mask('w1c'):08x}"
        want = f"({word}_now | {word}_hw)"
        props.append((f"read_{n}", f"!reading_{n} || prdata == {want}", f"reading_{n} && {want} != 0"))
        if not r.fields_of("rw", "w1c"):
            continue
        quiet.append(f"(({word}_now ^ {word}_was) & {rw}) == 0 && ({word}_was & ~{word}_now) == 0")
        reset = f"32'h{r.reset:08x}"
        props.append((f"reset_{n}", f"!in_reset || {word}_now == {reset}",
                      f"seen && !rst_n && rst_n_was && {word}_was != {reset}"))
        # Not a rule. It asks if every stored bit can be 1 at once, and then 0 at once.
        full = f"32'h{r.mask('rw', 'w1c'):08x}"
        props.append((f"ones_{n}", None, f"rst_n && {word}_now == {full}"))
        props.append((f"zeros_{n}", None, f"live && {word}_was == {full} && {word}_now == 0"))
        if r.fields_of("rw"):
            props.append((f"write_{n}", f"!written_{n} || (({word}_now ^ pwdata_was) & lanes_was & {rw}) == 0",
                          f"written_{n} && (({word}_was ^ pwdata_was) & lanes_was & {rw}) != 0"))
            held = f"{rw} & ~(written_{n} ? lanes_was : 32'h0)"
            props.append((f"hold_{n}", f"!live || (({word}_now ^ {word}_was) & {held}) == 0",
                          f"live && write_was && (({word}_was ^ pwdata_was) & {held}) != 0"))
        if r.fields_of("w1c"):
            props.append((f"set_{n}", f"!live || ({word}_sets & ~{word}_now) == 0",
                          f"live && ({word}_sets & {word}_clears) != 0"))
            props.append((f"clear_{n}", f"!live || ({word}_clears & ~{word}_sets & {word}_now) == 0",
                          f"live && ({word}_was & {word}_clears & ~{word}_sets) != 0"))
            kept = f"{w1c} & ~{word}_sets & ~{word}_clears"
            props.append((f"keep_{n}", f"!live || (({word}_now ^ {word}_was) & {kept}) == 0",
                          f"live && write_was && ({word}_was & {kept}) != 0"))
    if quiet:
        props.append(("quiet", "!(live && !access_was) || (" + "\n    && ".join(quiet) + ")",
                      "live && psel_was && !access_was && pwrite_was && mapped_was"))
    return props


def generate(block):
    """SystemVerilog for <name>_apb_props: the block, a memory of the last clock, the properties."""
    aw, hw, top = block.addr_width, block.hw_ports(), f"{block.name}_apb"
    inputs = [port[1:3] for port in apb.ports(block) if port[0] == "input"]
    outputs = [port[1:3] for port in apb.ports(block) if port[0] == "output"]
    hw_in = [port[1:3] for port in hw if port[0] == "input"]
    hw_out = [port[1:3] for port in hw if port[0] == "output"]
    props = properties(block)
    # Names in the map become ports that end in _o or _i. No name made up below ends like that.
    results = ["legal", "seen"] + [f"{n}_ok" for n, ok, _ in props if ok] + [f"{n}_case" for n, _, _ in props]
    ports = [f"  input wire {vrange(w)} {n}" for w, n in inputs + hw_in]
    ports += [f"  output wire {n}" for n in results]
    names = [n for _, n in inputs + outputs + hw_in + hw_out]
    stored = [r for r in block.registers if r.fields_of("rw", "w1c")]

    memory = [(w, f"{n}_was", n) for w, n in inputs if n != "clk"]
    memory += [(1, "access_was", "access"), (1, "mapped_was", " || ".join(f"at_{r.name}" for r in block.registers)),
               (1, "seen_was", "1'b1")]
    memory += [(32, f"r_{r.name}_was", f"r_{r.name}_now") for r in stored]
    memory += [(32, f"r_{r.name}_sets", spread(r, ["w1c"], "set_i")) for r in stored]

    out = ["// Generated by regforge from the register map. Rules for the APB block, seen from its pins.",
           f"module {top}_props (", ",\n".join(ports), ");"]
    out += [f"  wire {vrange(w)} {n};" for w, n in outputs + hw_out]
    out += [f"  {top} dut (", ",\n".join(f"    .{n}({n})" for n in names), "  );", "",
            "  wire access = psel && penable;"]
    for r in block.registers:
        out += [f"  wire at_{r.name} = paddr == {aw}'d{r.offset};",
                f"  wire reading_{r.name} = access && !pwrite && at_{r.name};",
                f"  wire [31:0] r_{r.name}_hw = {spread(r, ['ro'], 'i')};",
                f"  wire [31:0] r_{r.name}_now = {spread(r, ['rw', 'w1c'], 'o')};"]
    out += ["", "  // The clock before this one. seen is 0 only in the very first clock, when there is none."]
    out += [f"  reg {vrange(w)} {name};" for w, name, _ in memory]
    out += ["  initial seen_was = 1'b0;", "  always @(posedge clk) begin"]
    out += [f"    {name} <= {value};" for _, name, value in memory]
    out += ["  end", "  assign seen = seen_was;",
            "  wire live = seen && rst_n && rst_n_was;  // no reset, now or one clock ago",
            "  // Reset works at once, and its values stay until the first clock edge after it.",
            "  wire in_reset = !rst_n || (seen && !rst_n_was);",
            "  wire write_was = access_was && pwrite_was;",
            "  wire [31:0] lanes_was = {{8{pstrb_was[3]}}, {8{pstrb_was[2]}}, {8{pstrb_was[1]}}, {8{pstrb_was[0]}}};"]
    for r in stored:
        out.append(f"  wire written_{r.name} = live && write_was && paddr_was == {aw}'d{r.offset};")
        if r.fields_of("w1c"):
            out.append(f"  wire [31:0] r_{r.name}_clears = written_{r.name} ? "
                       f"(pwdata_was & lanes_was & 32'h{r.mask('w1c'):08x}) : 32'h0;")
    out += ["", "  // A master that follows the APB rules. The proofs do NOT assume this. Only the search",
            "  // for real cases does, so every case it finds is one a correct master can cause.",
            "  wire setup_was = seen && psel_was && !penable_was;",
            "  wire same = pwrite == pwrite_was && paddr == paddr_was && pwdata == pwdata_was && pstrb == pstrb_was;",
            "  assign legal = (access == setup_was) && (!setup_was || same) && !(psel && !pwrite && pstrb != 0);", ""]
    for name, ok, case in props:
        if ok:
            out.append(f"  assign {name}_ok = {ok};")
        out.append(f"  assign {name}_case = {case};")
    return "\n".join([*out, "endmodule", ""])
