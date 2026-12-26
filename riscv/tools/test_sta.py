"""Tests of the timing report. They need only Python, not yosys or nextpnr.

make sta-check          (or, in tools/: python3 -m unittest test_sta)
"""
import copy
import json
import re
import statistics
import unittest

import rv
import sta
import sta_sum
from sta_sum import Timing

SAVED = json.loads((rv.ROOT / "fpga/sta_seed1.json").read_text())
SEEDS = {name: v["core"]["runs"] for name, v in json.loads((rv.ROOT / "fpga/timing.json").read_text()).items()}
ARCS = [(a["kind"], a["ns"]) for a in SAVED["arcs"]]
SMALL = [("clk-to-q", 1.0), ("routing", 2.0), ("logic", 0.5), ("routing", 3.0), ("setup", 1.5)]

# What must come out. SMALL is worked out by hand. The numbers of the saved path are
# what nextpnr printed in its log for seed 1: Fmax 13.33 MHz, smallest slack 8316 ps
# at 12 MHz, 51.95 ns routing.
CASES = [
    ("a small path, 10 ns", SMALL, 10.0, dict(arrival=6.5, required=8.5, slack=2.0, wire=5.0)),
    ("the same, 7 ns is too fast", SMALL, 7.0, dict(arrival=6.5, required=5.5, slack=-1.0, wire=5.0)),
    ("the same, 8 ns just fits", SMALL, 8.0, dict(arrival=6.5, required=6.5, slack=0.0, wire=5.0)),
    ("the core at 12 MHz", ARCS, 1000 / 12, dict(arrival=73.783, required=82.099, slack=8.316, wire=51.95)),
    ("the core at 70 ns", ARCS, 70.0, dict(arrival=73.783, required=68.766, slack=-5.017, wire=51.95)),
]


def problem(time_path):
    """What is wrong with this version of time_path? None, or a text."""
    for name, arcs, period, want in CASES:
        got = time_path(list(arcs), period)
        if got is None:
            return "time_path returned nothing"
        for key, value in want.items():
            if abs(getattr(got, key) - value) > 0.006:
                return f"{name}: {key} is {getattr(got, key):.3f}, it must be {value:.3f}"
        if len(got.totals) != len(arcs) - 1 or abs(got.totals[0] - arcs[0][1]) > 1e-9 \
                or abs(got.totals[-1] - want["arrival"]) > 0.001:
            return f"{name}: totals must have one entry per arc before setup, and end at the arrival"
    return None


def wrong(change):
    """time_path with one mistake. change gets the arcs, the period and a right answer."""
    def version(arcs, period):
        wire = sum(d for k, d in arcs if k == "routing")
        totals = [sum(d for _, d in arcs[:n]) for n in range(1, len(arcs))]
        setup = arcs[-1][1]
        right = Timing(totals, totals[-1], period - setup, period - setup - totals[-1], wire)
        return change(right, setup, period)
    return version


WRONG = {
    "setup forgotten": lambda t, s, p: t._replace(required=p, slack=p - t.arrival),
    "setup added to the period": lambda t, s, p: t._replace(required=p + s, slack=p + s - t.arrival),
    "setup counted twice": lambda t, s, p: t._replace(arrival=t.arrival + s, slack=t.slack - s),
    "slack with the wrong sign": lambda t, s, p: t._replace(slack=-t.slack),
    "slack never below 0": lambda t, s, p: t._replace(slack=max(t.slack, 0)),
    "clock-to-out forgotten": lambda t, s, p: t._replace(arrival=t.arrival - t.totals[0], slack=t.slack + t.totals[0]),
    "wires not counted": lambda t, s, p: t._replace(wire=0),
    "delays instead of running totals": lambda t, s, p: t._replace(totals=t.totals[:1] * len(t.totals)),
    "empty": lambda t, s, p: None,
}


SIGNALS = ["wb_result[0]", "wb_data[28]", "rs2[28]", "cmp", "jump", "next_pc[2]", "redirect", "next pc, bit 4", "copy of pc[4]"]


def page_problem(page):
    """Does TIMING.md show the saved path? None, or a text."""
    t, fast = sta_sum.time_path(ARCS, 1000 / 12), sta_sum.time_path(ARCS, 70)
    report, _ = sta.text(SAVED, 1000 / 12)
    # The table: every row ends at an arc. LUTs and wire are what lies between two rows.
    rows = [[c.strip() for c in row.split("|")[1:-1]] for row in page.splitlines() if row.startswith("| `")]
    ends = [f"{total:.2f}" for total in t.totals]
    at = [ends.index(r[1]) if r[1] in ends else -1 for r in rows]
    if [r[0].split("`")[1] for r in rows] != SIGNALS or at != sorted(set(at)) or at[0] != 0 or at[-1] != len(ends) - 1:
        return "the table has other signals or times than the path"
    for row, a, b in zip(rows[1:], at, at[1:]):
        part = ARCS[a + 1:b + 1]
        luts = sum(kind == "logic" for kind, _ in part)
        if row[3:] != [str(luts or ""), f"{sum(ns for kind, ns in part if kind == 'routing'):.2f}"]:
            return f"the LUTs or the wire of {row[0]} are wrong"
    # The line of times under the diagram.
    times = re.findall(r"\d+\.\d+", re.search(r"^ \d.* setup .*$", page, re.M)[0])
    if times != [rows[i][1] for i in (0, 1, 2, 3, 5, 6, 8)] + [f"{ARCS[-1][1]:.2f}"]:
        return "the diagram has other times than the table"
    # The numbers in the text.
    share = 100 * t.wire / (1000 / 12 - t.slack)
    lut, wire = ([ns for kind, ns in ARCS if kind == k] for k in ("logic", "routing"))
    cut = t.totals[at[6]] + ARCS[at[6] + 1][1] + ARCS[-1][1]         # redirect, one wire, setup
    kept = [r["fmax"] for r in SEEDS["kept"]]
    shares = [100 * r["wires_ns"] / (r["wires_ns"] + r["cells_ns"]) for r in SEEDS["kept"]]
    late = statistics.median(r["fmax"] for r in SEEDS["late load"])
    for want in (report[report.index("clock period"):],
                 f"arrival stays {fast.arrival:.3f} ns, the required time is {fast.required:.3f} ns, and the slack is {fast.slack:.3f} ns",
                 f"PERIOD=70        # your sums in the report: slack {fast.slack:.3f} ns",
                 f"**{share:.0f} % of the time is wire.** A LUT costs {min(lut):.2f} to {max(lut):.2f} ns, "
                 f"a wire {min(wire):.2f} to {max(wire):.2f} ns",
                 f"from {min(kept)} to {max(kept)} MHz, with {min(shares):.0f} to {max(shares):.0f} % wire",
                 f"{t.totals[at[1]] - t.totals[0]:.2f} ns here, leave this path",
                 f"{late:.1f} instead of {statistics.median(kept):.1f} MHz",
                 f"about {cut:.1f} ns", f"about {1000 / cut:.1f} MHz"):
        if want not in page:
            return f"the page does not say: {want}"
    return None


# Mistakes in the page that page_problem must find.
PLANTED = [
    ("fills the upper bits | 5 |", "fills the upper bits | 6 |"), ("| 1 | 3.50 |", "| 1 | 3.60 |"),
    ("| `cmp` | 39.49", "| `cmp` | 38.29"), ("| `jump` |", "| `cmp` |"), ("48.34        62.82", "43.86        62.82"),
    ("setup 1.23\n", "setup 1.32\n"), ("15.2 MHz", "16.2 MHz"), ("65.8 ns", "64.8 ns"), ("**69 %", "**59 %"),
    ("the slack is -5.017", "the slack is -5.071"), ("report: slack -5.017", "report: slack 5.017"),
    ("8.316 ns   MET", "8.361 ns   MET"), ("13.9 instead", "14.9 instead"), ("12.48 to 13.64", "12.03 to 13.64"),
    ("17.59 ns", "19 ns"),
]


class Sum(unittest.TestCase):
    def test_time_path(self):
        self.assertIsNone(problem(sta_sum.time_path))

    def test_the_check_accepts_a_right_version_and_no_wrong_one(self):
        self.assertIsNone(problem(wrong(lambda t, s, p: t)))
        for name, change in WRONG.items():
            with self.subTest(name):
                self.assertIsNotNone(problem(wrong(change)))


class Report(unittest.TestCase):
    def setUp(self):
        if problem(sta_sum.time_path):            # one clear message is better than many
            self.skipTest("time_path has to be right first")

    def broken(self, change):
        run = copy.deepcopy(SAVED)
        change(run)
        return sta.disagreement(run)

    def test_the_saved_path_agrees_with_nextpnr(self):
        self.assertIsNone(sta.disagreement(SAVED))

    def test_a_path_that_does_not_agree_is_refused(self):
        changes = {
            "an arc is missing": lambda r: r["arcs"].pop(7),
            "an arc is 5 ps longer": lambda r: r["arcs"][3].update(ns=r["arcs"][3]["ns"] + 0.005),
            "another Fmax": lambda r: r.update(nextpnr_fmax_mhz=13.34),
            "another smallest slack": lambda r: r.update(nextpnr_worst_slack_ps=8310),
            "no setup": lambda r: r["arcs"].pop(),
            "all wires called logic": lambda r: [a.update(kind="logic") for a in r["arcs"] if a["kind"] == "routing"],
            "one wire called logic": lambda r: r["arcs"][3].update(kind="logic"),
            "a kind that this report does not know": lambda r: r["arcs"][1].update(kind="clk-skew"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.assertIsNotNone(self.broken(change))

    def test_met_and_violated(self):
        for period, met in ((75.02, True), (75.01, False)):      # nextpnr: 75.017 ns
            report, ok = sta.text(SAVED, period)
            self.assertEqual((ok, "MET" in report, "VIOLATED" in report), (met, met, not met))

    def test_the_page_shows_this_path(self):
        page = (rv.ROOT / "TIMING.md").read_text()
        self.assertIsNone(page_problem(page))
        rows = [row for row in page.splitlines() if row.startswith("| `")]
        swapped = page.replace(rows[2], "@@").replace(rows[3], rows[2]).replace("@@", rows[3])
        self.assertIsNotNone(page_problem(swapped), "two rows swapped")
        for old, new in PLANTED:
            with self.subTest(f"{old} -> {new}"):
                self.assertTrue(old in page, "not in the page")
                self.assertIsNotNone(page_problem(page.replace(old, new)))


if __name__ == "__main__":
    unittest.main()
