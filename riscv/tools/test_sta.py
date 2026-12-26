"""Tests of the timing report. They need only Python, not yosys or nextpnr.

make sta-check          (or, in tools/: python3 -m unittest test_sta)
"""
import copy
import json
import unittest

import rv
import sta
import sta_sum
from sta_sum import Timing

SAVED = json.loads((rv.ROOT / "fpga/sta_seed1.json").read_text())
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
        if problem(sta_sum.time_path):            # one clear message is better than seven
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
        """TIMING.md must have the end of the report, and its table the running totals."""
        page = (rv.ROOT / "TIMING.md").read_text()
        report, _ = sta.text(SAVED, 1000 / 12)
        self.assertTrue(report[report.index("clock period"):] in page, "TIMING.md shows another report")
        totals = {f"{t:.2f}" for t in sta_sum.time_path(ARCS, 1000 / 12).totals}
        shown = [row.split("|")[2].strip() for row in page.splitlines() if row.startswith("| `")]
        self.assertGreater(len(shown), 5)
        self.assertLessEqual(set(shown), totals)


if __name__ == "__main__":
    unittest.main()
