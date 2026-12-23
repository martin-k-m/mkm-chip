#!/usr/bin/env python3
"""Coverage closure over many seeds, with and without the data constraints.

Writes results/closure.json (the runs) and results/closure.svg (the figure).
"""
import json
import statistics
import sys
from math import log10

from sim import HERE, simulate

SEEDS = range(1, 21)
TRANSFERS = 3000
STYLES = [("constrained", "Weighted corners", "#1f5fbf", True),
          ("plain", "Plain random data and strobes", "#c2571a", False)]


def bins_at(first_hit, n):
    return sum(1 for t in first_hit if t <= n)


def run_all():
    data = {"map": "timer", "transfers": TRANSFERS, "runs": {}}
    for key, _, _, constrained in STYLES:
        data["runs"][key] = []
        for seed in SEEDS:
            report = simulate("timer", f"closure_{key}", seed=seed, transfers=TRANSFERS,
                              constrained=constrained)
            if report["checks"]:
                sys.exit(f"seed {seed} failed: {report['checks']}")
            data["total"] = report["coverage"]["total"]
            data["runs"][key].append(report["coverage"]["first_hit"])
    return data


def summary(data):
    total = data["total"]
    for key, title, _, _ in STYLES:
        runs = data["runs"][key]
        closed = sorted(r[-1] for r in runs if len(r) == total)
        final = [len(r) for r in runs]
        line = (f"{title}: {len(closed)} of {len(runs)} seeds reach {total} of {total} bins; "
                f"after {data['transfers']} transfers {min(final)} to {max(final)} bins")
        if closed:
            line += (f"; full closure at transfer {closed[0]} to {closed[-1]}, "
                     f"median {statistics.median(closed):g}")
        print(line)
        marks = [10, 30, 100, 300, 1000, data["transfers"]]
        print("    median bins: " + ", ".join(
            f"{statistics.median(bins_at(r, n) for r in runs):g} at {n}" for n in marks))


def figure(data):
    total, n_max = data["total"], data["transfers"]
    left, right, top, bottom = 80, 970, 90, 490

    def x(n):
        return left + (right - left) * log10(n) / log10(n_max)

    def y(bins):
        return bottom - (bottom - top) * bins / total

    def path(points):
        return " ".join(f"{x(n):.1f},{y(v):.1f}" for n, v in points)

    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 560" '
           'font-family="Helvetica, Arial, sans-serif" font-size="15" fill="#222">',
           '<rect width="1000" height="560" fill="#fff"/>',
           f'<text x="{left}" y="34" font-size="21">Functional coverage closure, '
           f'{data["map"]} register block ({total} bins)</text>']
    for v in [0, 20, 40, 60, total]:
        out.append(f'<line x1="{left}" y1="{y(v):.1f}" x2="{right}" y2="{y(v):.1f}" '
                   f'stroke="#ddd"/><text x="{left - 10}" y="{y(v) + 5:.1f}" '
                   f'text-anchor="end">{v}</text>')
    for n in [1, 3, 10, 30, 100, 300, 1000, 3000]:
        out.append(f'<line x1="{x(n):.1f}" y1="{top}" x2="{x(n):.1f}" y2="{bottom}" '
                   f'stroke="#eee"/><text x="{x(n):.1f}" y="{bottom + 22}" '
                   f'text-anchor="middle">{n}</text>')
    grid = sorted({round(n_max ** (i / 200)) for i in range(201)})
    for i, (key, title, colour, _) in enumerate(STYLES):
        runs = data["runs"][key]
        curves = [[bins_at(r, n) for r in runs] for n in grid]
        band = [(n, max(c)) for n, c in zip(grid, curves)]
        band += [(n, min(c)) for n, c in zip(grid, curves)][::-1]
        middle = [(n, statistics.median(c)) for n, c in zip(grid, curves)]
        out.append(f'<polygon points="{path(band)}" fill="{colour}" fill-opacity="0.15"/>')
        out.append(f'<polyline points="{path(middle)}" fill="none" stroke="{colour}" '
                   f'stroke-width="3"/>')
        final = statistics.median(len(r) for r in runs)
        ly = 340 + 26 * i
        out.append(f'<line x1="640" y1="{ly}" x2="672" y2="{ly}" stroke="{colour}" '
                   f'stroke-width="4"/><text x="682" y="{ly + 5}">{title}: '
                   f'{final:g} of {total}</text>')
    out.append(f'<text x="{(left + right) / 2}" y="535" text-anchor="middle">'
               'APB transfers (log scale)</text>')
    out.append(f'<text transform="translate(28 {(top + bottom) / 2}) rotate(-90)" '
               'text-anchor="middle">coverage bins hit</text>')
    out.append(f'<text x="{left}" y="60" font-size="14" fill="#555">Line: median of '
               f'{len(data["runs"]["plain"])} seeds. Band: lowest to highest seed. '
               'Icarus Verilog simulation.</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main():
    data = run_all()
    summary(data)
    results = HERE / "results"
    runs = ",\n".join(
        f'  "{key}": [\n' + ",\n".join("   " + json.dumps(r, separators=(",", ":"))
                                       for r in data["runs"][key]) + "\n  ]"
        for key, *_ in STYLES)
    head = {k: data[k] for k in ("map", "transfers", "total")}
    (results / "closure.json").write_text(
        json.dumps(head)[:-1] + ',\n "runs": {\n' + runs + "\n }}\n")
    (results / "closure.svg").write_text(figure(data))


if __name__ == "__main__":
    main()
