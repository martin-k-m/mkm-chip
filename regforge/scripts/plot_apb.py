#!/usr/bin/env python3
"""Draw one APB write and one read from a real simulation of the timer block.

Builds the APB version of maps/timer.toml, runs its testbench with Icarus Verilog,
reads the waveform file (VCD) and writes an SVG. No Python packages needed.
usage: scripts/plot_apb.py [out.svg]
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from regforge import __main__ as cli, regmap  # noqa: E402

# (label in the figure, signal name in the testbench, number of bits)
ROWS = [("PCLK", "clk", 1), ("PSEL", "psel", 1), ("PENABLE", "penable", 1),
        ("PWRITE", "pwrite", 1), ("PADDR", "paddr", 8), ("PWDATA", "pwdata", 32),
        ("PSTRB", "pstrb", 4), ("PREADY", "pready", 1), ("PSLVERR", "pslverr", 1),
        ("PRDATA", "prdata", 32), ("ctrl.prescale", "ctrl_prescale_o", 8)]
BLUE, BLACK, GREY = "#257de0", "#1a1a1a", "#8a8a8a"
LEFT, WIDE, ROW, TOP = 130, 780, 38, 100  # pixels


def simulate():
    """Run the generated testbench with a waveform dump, return the VCD text."""
    files = cli.outputs(regmap.load(ROOT / "maps" / "timer.toml"), bus="apb")
    files["dump.sv"] = ("module dump;\n  initial begin $dumpfile(\"apb.vcd\"); "
                        "$dumpvars(1, tb_timer_apb); end\nendmodule\n")
    with tempfile.TemporaryDirectory() as folder:
        cli.write(files, folder)
        subprocess.run(["iverilog", "-g2012", "-o", "sim.vvp", "-f", "sim.f", "dump.sv"],
                       cwd=folder, check=True)
        run = subprocess.run(["vvp", "sim.vvp"], cwd=folder, check=True,
                             capture_output=True, text=True)
        assert "PASS" in run.stdout, run.stdout
        return (Path(folder) / "apb.vcd").read_text()


def read_vcd(text):
    """{signal name: [(time in ns, value)]}. A value of None means x or z."""
    codes, waves = {}, {name: {} for _, name, _ in ROWS}
    time = 0
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "$var" and words[4] in waves:
            codes.setdefault(words[3], []).append(words[4])
        elif line[0] == "#":
            time = int(line[1:])
        elif line[0] in "01xzb":
            bits, code = (words[0][1:], words[1]) if line[0] == "b" else (line[0], line[1:])
            for name in codes.get(code, []):
                waves[name][time] = None if set(bits) & set("xz") else int(bits, 2)
    return {name: sorted(changes.items()) for name, changes in waves.items()}


def value(wave, time):
    return [v for t, v in wave if t <= time][-1]


def find_transfers(waves):
    """Rising clock edges of the first write (SETUP, ACCESS) and the read after it."""
    for edge in (t for t, v in waves["clk"] if v == 1):
        if value(waves["psel"], edge) and value(waves["pwrite"], edge) \
                and not value(waves["penable"], edge):
            edges = [edge + 10 * i for i in range(4)]
            seen = [tuple(value(waves[s], e) for s in ("psel", "penable", "pwrite"))
                    for e in edges]
            assert seen == [(1, 0, 1), (1, 1, 1), (1, 0, 0), (1, 1, 0)], seen
            return edges
    raise SystemExit("no write found in the waveform")


def text(x, y, words, size=13, color=BLACK, anchor="middle", extra=""):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{color}" '
            f'text-anchor="{anchor}"{extra}>{words}</text>')


def draw(waves):
    edges = find_transfers(waves)
    start, end = edges[0] - 6, edges[-1] + 6  # one ns outside the four phases

    def x(time):
        return LEFT + (time - start) * WIDE / (end - start)

    bottom = TOP + ROW * len(ROWS)
    width, height = LEFT + WIDE + 20, bottom + 82
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
           f'width="{width}" height="{height}" font-family="Helvetica, Arial, sans-serif">',
           f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
           text(20, 26, "APB: one write, then one read of the timer's ctrl register", 17,
                anchor="start", extra=' font-weight="bold"')]

    # Phase boxes. The testbench drives on falling edges, so a phase runs fall to fall.
    for i, phase in enumerate(("SETUP", "ACCESS", "SETUP", "ACCESS")):
        left, right = x(edges[i] - 5), x(edges[i] + 5)
        fill = "#e3effc" if phase == "ACCESS" else "#ffffff"
        svg.append(f'<rect x="{left:.1f}" y="66" width="{right - left:.1f}" height="24" '
                   f'fill="{fill}" stroke="{BLUE}"/>')
        svg.append(text((left + right) / 2, 83, phase, 13, extra=' font-weight="bold"'))
    for i, words in ((0, "write ctrl (all ones)"), (2, "read ctrl back")):
        svg.append(text((x(edges[i] - 5) + x(edges[i + 1] + 5)) / 2, 54, words, 14))

    # Rising edges, where the block samples. The two that complete a transfer are solid.
    for i, edge in enumerate(edges):
        dash = "" if i % 2 else ' stroke-dasharray="3 4"'
        svg.append(f'<line x1="{x(edge):.1f}" y1="{TOP - 6}" x2="{x(edge):.1f}" '
                   f'y2="{bottom}" stroke="{GREY}"{dash}/>')

    for row, (label, name, bits) in enumerate(ROWS):
        high, low = TOP + row * ROW + 6, TOP + row * ROW + 28
        svg.append(text(LEFT - 10, low - 6, label, 13, anchor="end"))
        wave = waves[name]
        # Cut the window into stretches of one value each.
        cuts = [(start, value(wave, start))]
        cuts += [(t, v) for t, v in wave if start < t < end]
        stretches = []
        for t, v in cuts:
            if not stretches or stretches[-1][1] != v:
                stretches.append((t, v))
        ends = [t for t, _ in stretches[1:]] + [end]
        if bits == 1:
            points = []
            for (t, v), until in zip(stretches, ends):
                y = high if v else low
                points += [f"{x(t):.1f},{y}", f"{x(until):.1f},{y}"]
            svg.append(f'<polyline points="{" ".join(points)}" fill="none" '
                       f'stroke="{BLUE}" stroke-width="2"/>')
            continue
        mid = (high + low) / 2
        for (t, v), until in zip(stretches, ends):
            a, b = x(t), x(until)
            svg.append(f'<polygon points="{a:.1f},{mid} {a + 4:.1f},{high} {b - 4:.1f},{high} '
                       f'{b:.1f},{mid} {b - 4:.1f},{low} {a + 4:.1f},{low}" fill="none" '
                       f'stroke="{BLUE}" stroke-width="2"/>')
            if b - a > 70:
                svg.append(text((a + b) / 2, mid + 4, f"0x{v:0{(bits + 3) // 4}x}", 12,
                                extra=' font-family="Menlo, Consolas, monospace"'))

    # The register must change at the edge that ends the write's ACCESS, not before.
    changes = [t for t, _ in waves["ctrl_prescale_o"] if start < t < end]
    assert changes == [edges[1]], changes
    for edge, words in ((edges[1], "write lands on this edge"),
                        (edges[3], "read data taken on this edge")):
        svg.append(text(x(edge), bottom + 18, "&#9650; " + words, 12))
    notes = ["Vertical lines are rising edges of PCLK. The testbench changes its signals on falling "
             "edges.",
             "During the read PWDATA is junk on purpose. PRDATA only counts in the read's ACCESS phase.",
             "Drawn by scripts/plot_apb.py from an Icarus Verilog simulation of the generated code."]
    svg += [text(20, bottom + 42 + 16 * i, note, 12, GREY, "start") for i, note in enumerate(notes)]
    return "\n".join(svg + ["</svg>", ""])


def main(out):
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(draw(read_vcd(simulate())))
    print(f"wrote {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "img" / "apb-waveform.svg")
