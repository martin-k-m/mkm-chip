#!/usr/bin/env python3
"""Draw docs/img/fifo-counterexample.svg from formal/binary-pointers-trace.json.

The trace is a counterexample that z3 found (tools/fifo_formal.py trace). Every value and
every marked step in the figure is read from it, and the script stops if the trace does
not tell the story in the notes. Another solver version may find another trace, so the
trace is kept in git and CI checks the figure against it.

Usage: python3 tools/plot_formal.py     (standard library only)
"""
import json
import os
import sys

from plot_fifo import BLUE, GREY, INK, text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACE = os.path.join(ROOT, "formal", "binary-pointers-trace.json")
OUT = os.path.join(ROOT, "docs", "img", "fifo-counterexample.svg")

RED = "#cf222e"
LEFT, STEP_W, ROW_H, TOP = 250, 44, 44, 100

ROWS = [("wclk", "write clock"), ("wgray", "write pointer (binary)"),
        ("wgray_wire", "wires to the read side"), ("rclk", "read clock"),
        ("wgray_s1", "after flip-flop 1"), ("wgray_s2", "after flip-flop 2"),
        ("rempty", "empty flag"), ("rinc", "read request"),
        ("words_in", "words written so far"), ("words_out", "words read so far")]
COUNTS = ("words_in", "words_out")


def find(steps, condition, what):
    for t in steps:
        if condition(t):
            return t
    sys.exit(f"plot_formal: not in the trace: {what}")


def main():
    with open(TRACE) as f:
        trace = json.load(f)
    s, last = trace["signals"], trace["step"]
    steps = range(1, last + 1)

    # the facts the figure points at
    change = find(steps, lambda t: s["ready"][t] == "1" and
                  sum(a != b for a, b in zip(s["wgray"][t - 1], s["wgray"][t])) > 1,
                  "a pointer step that changes two bits")
    old, new = s["wgray"][change - 1], s["wgray"][change]
    mixed = s["wgray_wire"][change]
    if mixed in (old, new):
        sys.exit("plot_formal: the wires show no mixed value")
    in_ff1 = find(range(change, last + 1), lambda t: s["wgray_s1"][t] == mixed, "mixed value in flip-flop 1")
    in_ff2 = find(range(in_ff1, last + 1), lambda t: s["wgray_s2"][t] == mixed, "mixed value in flip-flop 2")
    bad = find(steps, lambda t: int(s["words_out"][t], 2) > int(s["words_in"][t], 2), "a read too many")
    if bad != last or s["rempty"][bad - 1] != "0":
        sys.exit("plot_formal: the last step is not a read with the empty flag low")
    n_in, n_out = int(s["words_in"][bad], 2), int(s["words_out"][bad], 2)

    def x(t):
        return LEFT + STEP_W * t

    end = last + 1
    bottom = TOP + ROW_H * len(ROWS)
    width, height = x(end) + 24, bottom + 122
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Helvetica, Arial, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        text(20, 30, "Planted bug: binary pointers. The solver found a read from an empty FIFO", 18, weight="bold"),
        text(20, 52, f"Counterexample from yosys-smtbmc and z3, depth 4, {last} steps after the start. "
                     "A model, not a measurement on a chip."),
    ]
    for t, label in ((change, "1"), (in_ff1, "2"), (in_ff2, "3"), (bad, "4")):
        color = RED if t == bad else BLUE
        svg.append(f'<line x1="{x(t)}" y1="{TOP - 8}" x2="{x(t)}" y2="{bottom}" stroke="#8c959f" '
                   f'stroke-dasharray="4 4"/>')
        svg.append(f'<circle cx="{x(t)}" cy="{TOP - 18}" r="10" fill="{color}"/>')
        svg.append(text(x(t), TOP - 13.5, label, 12, "middle", "bold", "#ffffff"))

    for row, (name, label) in enumerate(ROWS):
        hi = TOP + ROW_H * row + 6
        lo, mid = hi + 26, hi + 13
        svg.append(text(20, mid + 5, label))
        svg.append(f'<line x1="20" y1="{hi + 35}" x2="{x(end)}" y2="{hi + 35}" stroke="{GREY}"/>')
        values = s[name][:end]
        if len(values[0]) == 1:                          # one bit: a line
            points = []
            for t, value in enumerate(values):
                y = hi if value == "1" else lo
                points += [f"{x(t)},{y}", f"{x(t + 1)},{y}"]
            svg.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{BLUE}" stroke-width="2"/>')
            continue
        start = 0                                        # a bus or a count: one box per value
        for t in range(1, end + 1):
            if t < end and values[t] == values[start]:
                continue
            wrong = (name not in COUNTS and values[start] == mixed and start >= change) or \
                    (name == "words_out" and start == bad)
            a, b = x(start), x(t)
            svg.append(f'<path d="M{a},{mid} L{a + 4},{hi} L{b - 4},{hi} L{b},{mid} L{b - 4},{lo} L{a + 4},{lo} Z" '
                       f'fill="{"#ffebe9" if wrong else "#ffffff"}" stroke="{RED if wrong else BLUE}" stroke-width="1.5"/>')
            shown = str(int(values[start], 2)) if name in COUNTS else values[start]
            svg.append(text((a + b) / 2, mid + 4.5, shown, 13, "middle", "bold" if wrong else "normal",
                            RED if wrong else INK, "Menlo, Consolas, monospace"))
            start = t

    notes = [
        f"1  the pointer goes {old} to {new}. Two bits change, and one of them is late: the wires show {mixed} (red).",
        f"2  a read clock edge takes {mixed} into flip-flop 1.    3  the next edge moves it into flip-flop 2.",
        f"    The read side compares its own pointer with {mixed}. They differ, so the empty flag stays low.",
        f"4  the reader takes word number {n_out}, but only {n_in} were written. With Gray code one bit changes, "
        "so there is no mixed value.",
    ]
    for i, note in enumerate(notes):
        svg.append(text(20, bottom + 26 + 22 * i, note))
    svg.append("</svg>")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="\n") as f:
        f.write("\n".join(svg) + "\n")
    print(f"plot_formal: wrote {os.path.relpath(OUT, ROOT)} (steps {change}, {in_ff1}, {in_ff2}, {bad})")


if __name__ == "__main__":
    main()
