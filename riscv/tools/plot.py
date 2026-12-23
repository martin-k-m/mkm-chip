#!/usr/bin/env python3
"""Draws the two figures from real runs:
   docs/img/pipeline.svg   sw/demo.S, clock by clock, read from the simulation
   docs/img/cpi.svg        build/programs.json, written by tools/programs.py
"""
import json
import re

import rv

IMG = rv.ROOT / "docs/img"
INK, SOFT, GRID = "#191919", "#666666", "#dddddd"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
FONT = 'font-family="Helvetica, Arial, sans-serif"'


def text(x, y, s, size=13, color=INK, anchor="start", extra=""):
    s = str(s).replace("&", "&amp;").replace("<", "&lt;")
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}" {extra}>{s}</text>'


def svg(name, w, h, title, body):
    IMG.mkdir(parents=True, exist_ok=True)
    (IMG / name).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" {FONT} '
        f'role="img" aria-label="{title}">\n<rect width="{w}" height="{h}" fill="#ffffff"/>\n'
        + "\n".join(body) + "\n</svg>\n")
    print("wrote", (IMG / name).relative_to(rv.ROOT))


# ---- pipeline diagram ------------------------------------------------------
def pipeline_events():
    """Follow every fetched instruction through the stages, and check it against
    the program counters that the simulation shows in each stage."""
    elf = rv.build_elf([rv.ROOT / "sw/demo.S"], rv.BUILD / "demo.elf")
    asm = {}
    for m in re.finditer(r"^(8[0-9a-f]+):\t[0-9a-f]+\s+(.*)$",
                         rv.run([f"{rv.GCC}objdump", "-d", "-M", "numeric,no-aliases", elf]), re.M):
        asm[int(m[1], 16)] = re.sub(r"\s*[<#].*", "", m[2]).replace("\t", " ").replace(",", ", ")
    out = rv.run(["vvp", "-n", rv.build_sim(), f"+hex={elf.with_suffix('.hex')}",
                  f"+tohost={rv.symbol(elf, 'tohost'):x}", "+pipe"])
    rows, clocks = [], []                          # rows: {pc, cells: {clock: stage}, killed}
    stages = [None] * 5                            # IF ID EX MEM WB: index into rows
    prev = None
    for clock, line in enumerate(re.findall(r"^PIPE (.*)$", out, re.M)):
        f = line.split()
        stall, redirect = f[5][0] == "1", f[5][1] == "1"
        if prev is None:
            fetch = True
        elif prev[1]:                              # redirect: IF and ID are thrown away
            for i in stages[:2]:
                if i is not None:
                    rows[i]["killed"] = clock
            stages = [None, None, None, stages[2], stages[3]]
            fetch = True
        elif prev[0]:                              # stall: IF and ID stay, EX gets a bubble
            stages = [stages[0], stages[1], None, stages[2], stages[3]]
            fetch = False
        else:
            stages = [None, *stages[:4]]
            fetch = True
        if fetch:
            rows.append({"pc": int(f[0], 16), "cells": {}, "killed": None})
            stages[0] = len(rows) - 1
        for s, seen in zip(stages[1:], f[1:5]):    # the simulation has the last word
            assert (s is not None) == (seen[0] == "1"), f"clock {clock}: {line}"
            assert s is None or rows[s]["pc"] == int(seen[1:], 16), f"clock {clock}: {line}"
        for k, s in enumerate(stages):
            if s is not None:
                rows[s]["cells"][clock] = k
        clocks.append({"stages": list(stages), "stall": stall, "fwd": f[6]})
        prev = (stall, redirect)
    for r in rows:
        r["asm"] = asm.get(r["pc"], "")
    return rows, clocks


def draw_pipeline():
    rows, clocks = pipeline_events()
    last = next(i for i, r in enumerate(rows) if r["asm"].startswith("or "))
    rows = rows[:last + 1]
    n = max(max(r["cells"]) for r in rows) + 1
    left, top, cw, ch = 240, 92, 46, 36
    w, h = 1000, top + ch * len(rows) + 66
    names = ["IF", "ID", "EX", "MEM", "WB"]
    body = [text(24, 32, "A real run, clock by clock: forwarding, one load-use wait, one flush", 18, extra='font-weight="bold"'),
            text(24, 54, "Each row is one instruction of sw/demo.S. Each column is one clock. Read from the simulation.", 13, SOFT),
            '<defs><marker id="b" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto">'
            f'<path d="M0 0L8 4L0 8z" fill="{BLUE}"/></marker></defs>']
    for c in range(n):
        body.append(text(left + cw * c + cw / 2, top - 10, c + 1, 12, SOFT, "middle"))
    for i, r in enumerate(rows):
        y = top + ch * i
        dead = r["killed"] is not None
        body.append(text(24, y + 22, r["asm"], 13, SOFT if dead else INK,
                         extra='font-family="Menlo, Consolas, monospace"'))
        for c, k in r["cells"].items():
            if c >= n:
                continue
            waits = clocks[c]["stall"] and k <= 1
            fill, edge = ("#fdeadf", ORANGE) if waits else ("#f2f2f2", "#bbbbbb") if dead else ("#e6f0fc", "#9cc3f2")
            body.append(f'<rect x="{left + cw * c + 1}" y="{y + 4}" width="{cw - 2}" height="{ch - 8}" rx="4" fill="{fill}" stroke="{edge}"/>')
            body.append(text(left + cw * c + cw / 2, y + 22, names[k], 12, SOFT if dead else INK, "middle"))
        if dead:
            x = left + cw * (max(r["cells"]) + 1) + 8
            body.append(text(x, y + 22, "thrown away: the branch was taken", 12, SOFT))
    for c in range(n):                             # forwarding: down one column, within one clock
        st, fwd = clocks[c]["stages"], clocks[c]["fwd"]
        for source, on, dx in ((3, fwd[0] == "1" or fwd[1] == "1", 17), (4, fwd[2] == "1" or fwd[3] == "1", -17)):
            if on and st[2] is not None and st[2] < len(rows):
                x = left + cw * c + cw / 2 + dx
                body.append(f'<path d="M{x} {top + ch * st[source] + ch - 5}V{top + ch * st[2] + 4}" '
                            f'stroke="{BLUE}" stroke-width="2" marker-end="url(#b)"/>')
    y = h - 24
    body += [f'<path d="M26 {y - 14}V{y + 2}" stroke="{BLUE}" stroke-width="2" marker-end="url(#b)"/>',
             text(38, y, "value forwarded to EX from MEM or WB", 13),
             f'<rect x="300" y="{y - 13}" width="22" height="16" rx="3" fill="#fdeadf" stroke="{ORANGE}"/>',
             text(330, y, "waits: the load has no value yet", 13),
             f'<rect x="560" y="{y - 13}" width="22" height="16" rx="3" fill="#f2f2f2" stroke="#bbbbbb"/>',
             text(590, y, "fetched after a taken branch, never finishes", 13)]
    svg("pipeline.svg", w, h, "Pipeline diagram", body)


# ---- CPI -------------------------------------------------------------------
def draw_cpi():
    data = sorted(json.loads((rv.BUILD / "programs.json").read_text()), key=lambda r: r["cpi"])
    left, top, bh, step, scale = 110, 118, 24, 42, 400
    w, h = 1000, top + step * len(data) + 40
    body = [text(24, 32, "Where the clocks go: clocks per instruction on six small C programs", 18, extra='font-weight="bold"'),
            text(24, 54, "Simulation, 16-entry branch predictor, memory that always answers in one clock, GCC 15.2 -O2 for RV32I.", 13, SOFT)]
    x = 24
    for color, label in ((BLUE, "the instruction itself (1.00)"), (ORANGE, "waiting for a load"), (AQUA, "flushed after a jump or taken branch")):
        body += [f'<rect x="{x}" y="74" width="14" height="14" rx="3" fill="{color}"/>', text(x + 20, 86, label, 13)]
        x += 48 + 7 * len(label)
    for v in (0, 0.5, 1.0, 1.5, 2.0):
        gx = left + v * scale
        body += [f'<path d="M{gx} {top - 8}V{h - 32}" stroke="{GRID}"/>', text(gx, h - 14, f"{v:.1f}", 12, SOFT, "middle")]
    for i, r in enumerate(data):
        y, x = top + step * i, left
        n = r["instructions"]
        body.append(text(left - 12, y + 17, r["name"], 14, anchor="end"))
        for color, value in ((BLUE, 1.0), (ORANGE, r["stall"] / n), (AQUA, r["flush"] / n)):
            width = value * scale
            if width > 2:
                body.append(f'<rect x="{x:.1f}" y="{y}" width="{width - 2:.1f}" height="{bh}" rx="3" fill="{color}"/>')
            x += width
        body.append(text(round(x + 8, 1), y + 17, f"{r['cpi']:.2f}", 14, extra='font-weight="bold"'))
        body.append(text(round(x + 48, 1), y + 17, f"no predictor: {r['off_cpi']:.2f}", 12, SOFT))
    svg("cpi.svg", w, h, "Clocks per instruction", body)


if __name__ == "__main__":
    draw_pipeline()
    draw_cpi()
