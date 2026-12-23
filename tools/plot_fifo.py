#!/usr/bin/env python3
"""Draw docs/img/async-fifo.svg from a real simulation of rtl/async_fifo.v.

Compiles and runs tb/tb_fifo_trace.v with Icarus Verilog, reads the signal changes it
prints, and draws them as waveforms. Nothing in the figure is typed in by hand: the
values, the edge times and the bit counts all come from the trace.

Usage: python3 tools/plot_fifo.py     (needs iverilog; standard library only)
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "img", "async-fifo.svg")

# column order of the TRACE lines in tb/tb_fifo_trace.v
NAMES = ["wclk", "winc", "wbin", "wgray", "rclk", "s1", "s2", "rempty", "rinc"]

BLUE, INK, GREY = "#257de0", "#1f2328", "#d0d7de"
LEFT, PLOT_W, ROW_H, TOP = 250, 760, 46, 92
BIT_W = 8        # spacing of the bits inside a bus box


def simulate():
    build = os.path.join(ROOT, "build")
    os.makedirs(build, exist_ok=True)
    exe = os.path.join(build, "fifo_trace")
    subprocess.run(["iverilog", "-g2005-sv", "-o", exe, "rtl/async_fifo.v", "tb/tb_fifo_trace.v"],
                   cwd=ROOT, check=True)
    out = subprocess.run(["vvp", "-n", exe], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    samples, mark, end = {}, None, None
    for line in out.splitlines():
        word = line.split()
        if word and word[0] == "TRACE":
            samples[float(word[1])] = dict(zip(NAMES, word[2:]))
        elif word and word[0] == "MARK":
            mark = float(word[1])
        elif word and word[0] == "END":
            end = float(word[1])
    if mark is None or end is None:
        sys.exit("plot_fifo: the trace has no MARK or END line")
    return sorted(samples.items()), mark, end


def changes(samples, name):
    """[(time, value)] with one entry each time the signal takes a new value."""
    result = []
    for time, values in samples:
        if not result or values[name] != result[-1][1]:
            result.append((time, values[name]))
    return result


def first_change(signal, after, value=None):
    for time, new in signal:
        if time > after and (value is None or new == value):
            return time, new
    sys.exit("plot_fifo: an expected signal change is missing from the trace")


def value_at(signal, t):
    return [v for time, v in signal if time <= t][-1]


def text(x, y, s, size=13, anchor="start", weight="normal", color=INK, font=""):
    family = f' font-family="{font}"' if font else ""
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" text-anchor="{anchor}"{family} '
            f'font-weight="{weight}" fill="{color}">{s}</text>')


def main():
    samples, mark, end = simulate()
    sig = {name: changes(samples, name) for name in NAMES}
    t0, t1 = mark - 4.0, end

    # the facts the figure points at, all read from the trace
    t_write, new_bin = first_change(sig["wbin"], mark)
    old_bin = value_at(sig["wbin"], t_write - 0.001)
    old_gray = value_at(sig["wgray"], t_write - 0.001)
    new_gray = value_at(sig["wgray"], t_write)
    t_s1, _ = first_change(sig["s1"], t_write)
    t_s2, _ = first_change(sig["s2"], t_write)
    t_low, _ = first_change(sig["rempty"], t_write, "0")
    t_high, _ = first_change(sig["rempty"], t_low, "1")
    bin_changed = sum(a != b for a, b in zip(old_bin, new_bin))
    gray_changed = sum(a != b for a, b in zip(old_gray, new_gray))
    if not (t_write < t_s1 < t_s2 < t_low < t_high):
        sys.exit("plot_fifo: the edges are not in the expected order")

    def x(t):
        return LEFT + PLOT_W * (t - t0) / (t1 - t0)

    rows = [
        ("wclk", "write clock (10 ns)", "bit"),
        ("winc", "write request", "bit"),
        ("wbin", "write pointer, binary", "bus"),
        ("wgray", "write pointer, Gray", "bus"),
        ("rclk", "read clock (14 ns)", "bit"),
        ("s1", "Gray after flip-flop 1", "bus"),
        ("s2", "Gray after flip-flop 2", "bus"),
        ("rempty", "empty flag (read side)", "bit"),
        ("rinc", "read request", "bit"),
    ]
    height = TOP + ROW_H * len(rows) + 92
    width = LEFT + PLOT_W + 30
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Helvetica, Arial, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        text(20, 30, "One write crossing from the write clock to the read clock", 18, weight="bold"),
        text(20, 52, f"Simulation of rtl/async_fifo.v. The pointer goes {int(old_bin, 2)} to "
                     f"{int(new_bin, 2)}: {bin_changed} binary bits change, {gray_changed} Gray bit changes."),
    ]

    # dashed lines at the edges that matter, with a number at the top
    marks = [(t_write, "A"), (t_s1, "1"), (t_s2, "2"), (t_low, "3"), (t_high, "4")]
    bottom = TOP + ROW_H * len(rows)
    for t, label in marks:
        svg.append(f'<line x1="{x(t):.1f}" y1="{TOP - 8}" x2="{x(t):.1f}" y2="{bottom}" '
                   f'stroke="#8c959f" stroke-width="1" stroke-dasharray="4 4"/>')
        svg.append(f'<circle cx="{x(t):.1f}" cy="{TOP - 18}" r="10" fill="{BLUE}"/>')
        svg.append(text(x(t), TOP - 13.5, label, 12, "middle", "bold", "#ffffff"))

    for row, (name, label, kind) in enumerate(rows):
        top = TOP + ROW_H * row + 8
        hi, lo = top, top + 28
        svg.append(text(20, top + 19, label))
        svg.append(f'<line x1="20" y1="{top + 37}" x2="{LEFT + PLOT_W}" y2="{top + 37}" stroke="{GREY}"/>')

        # segments of constant value inside the window
        points = [(t0, value_at(sig[name], t0))]
        points += [(t, v) for t, v in sig[name] if t0 < t < t1]
        segments = [(t, points[i + 1][0] if i + 1 < len(points) else t1, v)
                    for i, (t, v) in enumerate(points)]

        if kind == "bit":
            path = []
            for i, (start, stop, value) in enumerate(segments):
                y = hi if value == "1" else lo
                path.append(f'{"M" if i == 0 else "L"}{x(start):.1f},{y} L{x(stop):.1f},{y}')
                if name == "rempty" and value == "1":
                    svg.append(f'<rect x="{x(start):.1f}" y="{hi}" width="{x(stop) - x(start):.1f}" '
                               f'height="28" fill="{BLUE}" fill-opacity="0.15"/>')
            svg.append(f'<path d="{" ".join(path)}" fill="none" stroke="{BLUE}" stroke-width="2"/>')
        else:
            previous = None
            for start, stop, value in segments:
                a, b, mid = x(start), x(stop), (hi + lo) / 2
                svg.append(f'<path d="M{a:.1f},{mid} L{a + 4:.1f},{hi} L{b - 4:.1f},{hi} L{b:.1f},{mid} '
                           f'L{b - 4:.1f},{lo} L{a + 4:.1f},{lo} Z" fill="#ffffff" stroke="{BLUE}" '
                           f'stroke-width="1.5"/>')
                for i, bit in enumerate(value):             # one text per bit, fixed spacing
                    bx = (a + b) / 2 + (i - (len(value) - 1) / 2) * BIT_W
                    changed = previous is not None and bit != previous[i]
                    svg.append(text(bx, mid + 4.5, bit, 13, "middle", "bold" if changed else "normal",
                                    BLUE if changed else INK, "Menlo, Consolas, monospace"))
                    if changed:                             # underline the bits that changed
                        svg.append(f'<rect x="{bx - 4:.1f}" y="{mid + 7.5}" width="8" height="2" fill="{BLUE}"/>')
                previous = value

    notes = [
        f"A  write clock edge: the word is stored, both forms of the pointer change (underlined bits).",
        "1  first read clock edge after that: flip-flop 1 takes the Gray pointer.    "
        "2  next edge: flip-flop 2 takes it.",
        "3  next edge: the empty flag goes low, so the reader may take the word.    "
        "4  the word is read and empty goes high on the same edge.",
    ]
    for i, note in enumerate(notes):
        svg.append(text(20, bottom + 28 + 22 * i, note, 13))
    svg.append("</svg>")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="\n") as f:
        f.write("\n".join(svg) + "\n")
    print(f"plot_fifo: wrote {os.path.relpath(OUT, ROOT)} "
          f"(pointer {old_bin} to {new_bin} binary, {old_gray} to {new_gray} Gray)")


if __name__ == "__main__":
    main()
