#!/usr/bin/env python3
"""Three nodes on one bus, each with its own clock, delays and flipped bits (tb/tb_bus.v).

  python3 tools/bus.py            all checks, 16 clocks per bit

The wire comes from mkm-can's encoder. What each node must report comes from follow_all(), run on
the bits that this node saw. Exits with 1 on any difference.
"""
import collections
import os
import random
import subprocess
import sys

import canref
from canref import BUILD, ROOT
from compare import CLOCK_PS, CODES, RTL, data_word, expected_frame, finish, logged_frame, random_frame

NODES = 3
IDLE_NODE = (0, 0, 0, 0, ())                     # a frame that is never sent


def compile_bus(clocks=16, rtl_dir=ROOT, name="bus"):
    exe = os.path.join(BUILD, f"{name}_{clocks}")
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", f"-Ptb_bus.N={clocks}", "-s", "tb_bus", "-o", exe]
                   + [os.path.join(rtl_dir, path) for path in RTL] + [os.path.join(ROOT, "tb", "tb_bus.v")], check=True)
    return exe


class Node:
    """The settings of one node for one round, and the text line for them."""

    def __init__(self, period, out_ps, in_ps, frame=None, when=0, flip=-1, spikes=(0, 0, 0, 0)):
        self.period, self.out_ps, self.in_ps = period, out_ps, in_ps
        self.frame, self.when, self.flip, self.spikes = frame, when, flip, spikes

    def line(self):
        ident, ext, rtr, dlc, data = self.frame or IDLE_NODE
        return (f"{self.period} {self.out_ps} {self.in_ps} {int(self.frame is not None)} {self.when} "
                f"{ident:x} {ext} {rtr} {dlc:x} {data_word(data):x} {self.flip} "
                + " ".join(map(str, self.spikes)))


def simulate(exe, rounds, extra=()):
    """Run (bit time, nodes) rounds. Returns for each round {node: events}, {node: bits}, {name: time}."""
    vectors, log = f"{exe}.in", f"{exe}.out"
    rng = random.Random("gaps")
    with open(vectors, "w") as f:
        for tbit, nodes in rounds:
            f.write(f"{tbit} {rng.randrange(tbit)}\n" + "".join(node.line() + "\n" for node in nodes))
    try:
        subprocess.run(["vvp", "-n", exe, f"+IN={vectors}", f"+OUT={log}", *extra], check=True, timeout=1500,
                       stdout=subprocess.DEVNULL, cwd=ROOT)
    except subprocess.TimeoutExpired:
        return []
    out, events, heard, times = [], collections.defaultdict(list), {}, {}
    with open(log) as f:
        for line in f:
            word, *rest = line.split()
            if word == "NEXT":
                out.append((events, heard, times))
                events, heard, times = collections.defaultdict(list), {}, {}
            elif word == "R":
                events[int(rest[0])].append(("ok", logged_frame(rest[1:])))
            elif word == "E":
                events[int(rest[0])].append((CODES.get(rest[1], "?"), None))
            elif word == "T":
                events[int(rest[0])].append(("sent", rest[1]))
            elif word == "H":
                heard[int(rest[0])] = rest[2][len(rest[2]) - int(rest[1]):].rstrip("1")
            elif word == "Q":
                times[int(rest[0])] = int(rest[1])
            elif word == "S":
                times["start"] = int(rest[0])
            elif word == "TIMEOUT":
                events["bus"].append("TIMEOUT")
    return out


def clock(rng, spread):
    return 2 * round(CLOCK_PS / 2 * (1 + rng.uniform(-spread, spread)))


def bits_text(wire):
    """The bits from the first dominant one to the last dominant one. The rest is an idle bus."""
    return "".join(map(str, wire)).strip("1")


def reported(results):
    return [(verdict, expected_frame(frame) if frame else None) for verdict, _, frame, *_ in results]


# ------------------------------------------------------------ one sender, two receivers

def flipped(wire, bit):
    return wire if bit < 0 else wire[:bit] + [1 - wire[bit]] + wire[bit + 1:]


def turns_round(rng, clocks, delay_ps, spread=0.004):
    """One node sends. In most rounds one or both receivers read one bit wrong, each a bit of its own."""
    sender, frame = rng.randrange(NODES), random_frame(rng)
    size = len(canref.c_encode(frame, 1))
    nodes = [Node(clock(rng, spread), rng.randrange(delay_ps), rng.randrange(delay_ps)) for _ in range(NODES)]
    nodes[sender].frame = frame
    receivers = [n for n in range(NODES) if n != sender]
    for n in rng.sample(receivers, rng.choice([0, 1, 1, 2])):
        nodes[n].flip = rng.randrange(size)
    return sender, (nodes[sender].period * clocks, nodes)


def turns_expected(sender, nodes, stats):
    """{node: events}, {node: bits}"""
    frame = nodes[sender].frame
    receivers = [n for n in range(NODES) if n != sender]
    silent = canref.c_encode(frame, 0)
    slot = len(silent) - 9
    acks = 0
    for n in receivers:
        results, _ = canref.follow_all(flipped(silent, nodes[n].flip))
        places = [result[3] for result in results if result[3] is not None]
        if places not in ([], [slot]):
            return None                          # damage that makes a node acknowledge somewhere else
        acks += places == [slot]
    wire = canref.c_encode(frame, acks > 0)
    events, bits = {sender: [("sent", str(int(acks > 0)))]}, {sender: wire}
    for n in receivers:
        bits[n] = flipped(wire, nodes[n].flip)
        events[n] = reported(canref.follow_all(bits[n])[0])
    stats["frames"] += 1
    stats["receivers with a flipped bit"] += sum(nodes[n].flip >= 0 for n in receivers)
    stats["only one of the two receivers saw an error"] += (
        len({events[n] == [("ok", expected_frame(frame))] for n in receivers}) == 2)
    stats["not acknowledged"] += not acks
    return events, bits


def differences(label, got, want):
    """Compare events and bits of each round. `want` has None where nothing is predicted."""
    problems = [] if len(got) == len(want) else [f"{label}: {len(got)} rounds, wanted {len(want)}"]
    for k, (have, expected) in enumerate(zip(got, want)):
        if expected is None:
            continue
        events, heard, _ = have
        if "bus" in events:
            problems.append(f"{label}: round {k}: {events['bus']}")
        for n in range(NODES):
            if events[n] != expected[0].get(n, []):
                problems.append(f"{label}: round {k} node {n}: got {events[n]}, wanted {expected[0].get(n, [])}")
            if heard[n] != bits_text(expected[1][n]):
                problems.append(f"{label}: round {k} node {n}: read {heard[n]}, wanted {bits_text(expected[1][n])}")
    return problems


def check_turns(exe, clocks, count, rng, stats, delay_ps=CLOCK_PS):
    rounds, want = [], []
    while len(rounds) < count:
        sender, one = turns_round(rng, clocks, delay_ps)
        expected = turns_expected(sender, one[1], stats)
        if expected:
            rounds.append(one)
            want.append(expected)
    return differences("turns", simulate(exe, rounds), want)


# --------------------------------------------------------------- short spikes

def check_spikes(exe, clocks, count, rng, stats):
    """1 to 3 spikes of one clock inside one bit of the frame, away from the place where it is read.

    They turn a recessive bit dominant for a moment, or a dominant one recessive. Nothing may be lost.
    """
    rounds, want = [], []
    for _ in range(count):
        sender, (tbit, nodes) = turns_round(rng, clocks, CLOCK_PS // 4, spread=0.0005)
        wire = canref.c_encode(nodes[sender].frame, 1)
        for n, node in enumerate(nodes):
            node.flip = -1
            if n != sender:
                bit = rng.randrange(1, len(wire))
                at = rng.randint(CLOCK_PS, 3 * CLOCK_PS)
                node.spikes = (bit * tbit + at, rng.randint(1, 3), CLOCK_PS + 100, 5 * CLOCK_PS // 2)
                stats["with spikes in a " + ("recessive" if wire[bit] else "dominant") + " bit"] += 1
        rounds.append((tbit, nodes))
        want.append(turns_expected(sender, nodes, collections.Counter()))
    return differences("spikes", simulate(exe, rounds), want)


def main():
    stats = collections.Counter()
    count = 1500
    exe = compile_bus(16)
    problems = check_turns(exe, 16, count, random.Random("bus"), stats)
    print(f"three nodes, own clocks and delays: {count} frames, {len(problems)} differences")
    found = check_spikes(exe, 16, 500, random.Random("spikes"), stats)
    print(f"short spikes inside a frame: 500 frames, {len(found)} differences")
    problems += found
    for key, value in stats.items():
        print(f"  {value:6} {key}")
    finish(problems)
    print("bus: all the same")


if __name__ == "__main__":
    main()
