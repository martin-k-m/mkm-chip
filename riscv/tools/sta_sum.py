"""The arithmetic of a setup check: add up the arcs of one path, compare with the clock.

tools/sta.py prints a report with it, tools/test_sta.py checks it (`make sta-check`).
"""
from collections import namedtuple

# All in ns. totals: the running total after each arc before the setup arc.
Timing = namedtuple("Timing", "totals arrival required slack wire")


def time_path(arcs, period):
    """arcs: (kind, delay) in path order. kind is "clk-to-q", "routing", "logic" or "setup".
    period: the time between two clock edges."""
    totals, total, wire, setup = [], 0.0, 0.0, 0.0
    for kind, delay in arcs:
        if kind == "setup":
            setup = delay             # not travel time: the data must be there this long before the edge
            continue
        total += delay
        totals.append(total)
        if kind == "routing":
            wire += delay
    arrival = total                   # when the data reaches the last register
    required = period - setup         # when it has to be there
    return Timing(totals, arrival, required, required - arrival, wire)
