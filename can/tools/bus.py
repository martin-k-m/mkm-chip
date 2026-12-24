#!/usr/bin/env python3
"""Three nodes on one bus, each with its own clock, delays and flipped bits (tb/tb_bus.v).

  python3 tools/bus.py            all checks
  python3 tools/bus.py demo       two nodes start together, and one goes quiet
  python3 tools/bus.py tolerance  how far may the clocks of two nodes be apart, with delay on the bus?

The wire comes from mkm-can's encoder. What each node must report comes from follow_all(), run on
the bits that this node saw. Who wins arbitration comes from mkm-can's bus simulator. Exits with 1 on any difference.
"""
import collections
import multiprocessing
import os
import random
import re
import subprocess
import sys

import canref
from canref import BUILD, ROOT
from compare import CLOCK_PS, CODES, RTL, data_word, expected_frame, finish, logged_frame, random_frame, rivals

NODES = 3
MAYBE = None
IDLE_NODE = (0, 0, 0, 0, ())                     # a frame that is never sent


class Timing:
    """A bit timing, in quanta. One quantum is `brp` clocks."""

    def __init__(self, brp, prop, phase1, phase2, sjw):
        self.brp, self.prop, self.phase1, self.phase2, self.sjw = brp, prop, phase1, phase2, sjw
        self.quanta = 1 + prop + phase1 + phase2
        self.clocks = brp * self.quanta

    def one_way(self):
        """Longest delay in clocks from one node's TX pin to another node's RX pin.

        Out and back must fit into Prop_Seg. The node itself needs up to 5 clocks of it, for the two
        flip-flops on each input and the asynchronous clocks, and up to one quantum to see the edge.
        """
        return (self.brp * (1 + self.prop) - 5 - (self.brp - 1)) / 2

    def tolerance(self):
        """What one clock may be off, by the two conditions in the Bosch paper on CAN bit timing."""
        return min(min(self.phase1, self.phase2) / (2 * (13 * self.quanta - self.phase2)),
                   self.sjw / (20 * self.quanta))

    def __str__(self):
        return (f"{self.clocks} clocks per bit: prescaler {self.brp}, segments 1 + {self.prop} + {self.phase1} + "
                f"{self.phase2}, SJW {self.sjw}")


SHORT = Timing(1, 7, 4, 4, 2)                    # the timing of tb_can
FPGA = Timing(1, 13, 5, 5, 4)                    # for 500 kbit/s from a 12 MHz clock
SLOW = Timing(4, 13, 5, 5, 4)                    # the same shape at 125 kbit/s


def compile_bus(timing, rtl_dir=ROOT, name="bus"):
    exe = os.path.join(BUILD, f"{name}_{timing.clocks}")
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", f"-Ptb_bus.N={timing.clocks}",
                    f"-Ptb_bus.BRP={timing.brp}", f"-Ptb_bus.TSEG1={timing.prop + timing.phase1}",
                    f"-Ptb_bus.TSEG2={timing.phase2}", f"-Ptb_bus.SJW={timing.sjw}", "-s", "tb_bus", "-o", exe]
                   + [os.path.join(rtl_dir, path) for path in RTL] + [os.path.join(ROOT, "tb", "tb_bus.v")], check=True)
    return exe


class Node:
    """The settings of one node for one round, and the text line for them."""

    def __init__(self, period, out_ps, in_ps, frame=None, when=0, flip=-1, spikes=(0, 0, 0, 0), off=False):
        self.period, self.out_ps, self.in_ps = period, out_ps, in_ps
        self.frame, self.when, self.flip, self.spikes, self.off = frame, when, flip, spikes, off

    def line(self):
        ident, ext, rtr, dlc, data = self.frame or IDLE_NODE
        return (f"{self.period} {self.out_ps} {self.in_ps} {2 if self.off else int(self.frame is not None)} {self.when} "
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
            elif word == "L":
                events[int(rest[0])].append(("lost", None))
            elif word == "X":
                events[int(rest[0])].append(("stopped: " + CODES.get(rest[1], "?"), None))
            elif word == "W":
                times.setdefault("pins", []).append(rest)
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
    """The bits from the first dominant one to the last dominant one. The rest is an idle bus.

    MAYBE stands for a recessive bit that a node may miss. The result is a regular expression.
    """
    return "".join("1?" if bit is MAYBE else str(bit) for bit in wire).strip("1")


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
        if nodes[n].flip == slot and bits[n][slot]:
            events[n] = [("bit", None)]          # it sent the ACK and did not read it back
            stats["ACK sent, but read back as recessive"] += 1
    stats["frames"] += 1
    stats["receivers with a flipped bit"] += sum(nodes[n].flip >= 0 for n in receivers)
    stats["only one of the two receivers saw an error"] += (
        len({events[n] == [("ok", expected_frame(frame))] for n in receivers}) == 2)
    stats["not acknowledged"] += not acks
    return events, bits


def round_differences(have, expected):
    """Texts about one round. `expected` is ({node: events}, {node: bits}). Nodes that are off are not in it."""
    (events, heard, _), problems = have, []
    if "bus" in events:
        problems.append(str(events["bus"]))
    for n in expected[1]:
        if events[n] != expected[0].get(n, []):
            problems.append(f"node {n}: got {events[n]}, wanted {expected[0].get(n, [])}")
        if not re.fullmatch(bits_text(expected[1][n]), heard[n]):
            problems.append(f"node {n}: read {heard[n]}, wanted {bits_text(expected[1][n])}")
    return problems


def differences(label, got, want):
    problems = [] if len(got) == len(want) else [f"{label}: {len(got)} rounds, wanted {len(want)}"]
    for k, (have, expected) in enumerate(zip(got, want)):
        problems += [f"{label}: round {k}: {text}" for text in round_differences(have, expected)]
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

    They turn a recessive bit dominant for a moment, or a dominant one recessive. In half of the frames
    with a long dominant run, every bit of that run but the first gets one spike. Nothing may be lost.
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
                run = "".join(map(str, wire)).find("00000")
                if run >= 0 and rng.random() < 0.5:
                    node.spikes = ((run + 1) * tbit + at, 4, CLOCK_PS + 100, tbit)
                    stats["with a spike in every bit of a dominant run"] += 1
                    continue
                node.spikes = (bit * tbit + at, rng.randint(1, 3), CLOCK_PS + 100, 5 * CLOCK_PS // 2)
                stats["with spikes in a " + ("recessive" if wire[bit] else "dominant") + " bit"] += 1
        rounds.append((tbit, nodes))
        want.append(turns_expected(sender, nodes, collections.Counter()))
    return differences("spikes", simulate(exe, rounds), want)


# ------------------------------------------------------------- arbitration

def follow_queue(requests, first, on):
    """What must happen if the nodes in `first` take part in the first arbitration.

    The others have a request too, but too late, so they join after the first frame. mkm-can's
    simulator plays the frames. Returns ({node: events}, {node: bits}), number of arbitrations lost.
    """
    bus = canref.Bus(NODES)
    events, wire, lost = {n: [] for n in on}, [], 0
    taking_part = set(first)
    for n in first:
        bus.send(n, requests[n])
    while taking_part:
        senders, frame = bus.step()
        for n in on:
            if n in senders:
                events[n].append(("sent", "1"))
            else:
                if n in taking_part:
                    events[n].append(("lost", None))
                    lost += 1
                events[n].append(("ok", expected_frame(frame)))
        # A faster node ends its pause of 3 bits earlier. Its start bit can come in the third pause
        # bit of a slower node, and there it is a good start bit too.
        wire += ([1, 1, MAYBE] if wire else []) + canref.c_encode(frame, 1)
        taking_part -= set(senders)
        for n in requests:
            if n not in first:
                bus.send(n, requests[n])
                taking_part.add(n)
        first = requests
    return (events, {n: wire for n in on}), lost


def arbitration_round(rng, timing, senders):
    """2 or 3 nodes with a request. Clocks and delays up to the limits of this bit timing.

    The last request comes 40 bits after the first at most. The shortest frame with its pause has 47
    bits, so a node that is too late for the first arbitration is always there for the second one.
    """
    limit = timing.tolerance()
    most = int(timing.one_way() * CLOCK_PS / 2)
    bit = timing.clocks * CLOCK_PS
    nodes = []
    for _ in range(NODES):
        off = rng.choice([-limit, limit, rng.uniform(-limit, limit)])
        nodes.append(Node(2 * round(CLOCK_PS / 2 * (1 + off)), *(rng.choice([0, most, rng.randrange(most)]) for _ in "io")))
    order = rng.sample(range(NODES), NODES)
    frames = rivals(rng, senders)
    if senders == 3 and rng.random() < 0.05:
        frames[1] = frames[0]                    # the very same frame from two nodes: both win
    kind = rng.choice(["together", "within a bit", "within a bit", "within 40 bits"])
    for n, frame in zip(order, frames):
        nodes[n].frame = frame
        nodes[n].when = {"together": 0, "within a bit": rng.randrange(bit), "within 40 bits": rng.randrange(40 * bit)}[kind]
    if senders == 2 and rng.random() < 0.5:
        nodes[order[2]].off = True               # only two nodes on the bus: the loser gives the ACK
    return bit, nodes


def check_arbitration(exe, timing, count, rng, stats):
    """Winner, order, contents and every bit as mkm-can's simulator says, for all nodes."""
    rounds = [arbitration_round(rng, timing, 2 + k % 2) for k in range(count)]
    got = simulate(exe, rounds)
    problems = [] if len(got) == count else [f"arbitration: {len(got)} rounds, wanted {count}"]
    for k, (have, (_, nodes)) in enumerate(zip(got, rounds)):
        requests = {n: node.frame for n, node in enumerate(nodes) if node.frame}
        on = [n for n, node in enumerate(nodes) if not node.off]
        times = have[2]
        if "start" not in times or any(n not in times for n in requests):
            problems.append(f"arbitration: round {k}: no start bit or no request")
            continue
        # A node takes part if its request is in the buffer when it reads the first start bit. That is
        # 1 to 2 clocks after the edge arrives, up to one quantum more, and then the way to the sample.
        # Between the two limits both are right: it depends on the phase of the node's clock.
        sure, maybe = [], []
        for n in requests:
            node = nodes[n]
            waits_since = times[n] + node.period / 2
            read = times["start"] + node.in_ps + node.period * (
                1 + timing.brp * (1 + timing.prop + timing.phase1))
            if waits_since <= read - 1000:
                sure.append(n)
            elif waits_since <= read + node.period * timing.brp + 1000:
                maybe.append(n)
        texts = []
        for pick in range(1 << len(maybe)):
            first = sure + [n for i, n in enumerate(maybe) if pick >> i & 1]
            if not first:
                continue
            expected, lost = follow_queue(requests, first, on)
            texts = round_differences(have, expected)
            if not texts:
                stats[f"{len(first)} nodes in the first arbitration"] += 1
                stats["arbitrations lost, and the frame of the winner received"] += lost
                stats["nodes that took part without a start bit of their own"] += sum(
                    times[n] > times["start"] + nodes[n].in_ps + 3 * nodes[n].period for n in first)
                stats["start bits read in the third pause bit"] += sum(
                    len(bits_text(expected[1][n]).replace("?", "")) - len(have[1][n]) for n in on)
                stats["rounds with only two nodes on the bus"] += len(on) == 2
                stats["rounds with the same frame from two nodes"] += len(set(requests.values())) < len(requests)
                stats["rounds where the phase of a clock decides who takes part"] += bool(maybe)
                break
        problems += [f"arbitration: round {k}: {text}" for text in texts]
    return problems


# ------------------------------------------------- the sender reads one bit wrong

def bit_error_expected(sender, nodes, stats):
    """The sender alone reads one bit wrong. None if a receiver would acknowledge somewhere else.

    In the id it can look like lost arbitration. Anywhere else the sender must stop at that bit. There
    are no error flags yet, so the receivers find out by themselves.
    """
    frame, bit = nodes[sender].frame, nodes[sender].flip
    receivers = [n for n in range(NODES) if n != sender]
    sent, good = canref.c_encode(frame, 0), canref.c_encode(frame, 1)
    slot = len(sent) - 9
    if bit == slot:                              # the ACK is there, but the sender does not see it
        stats["ACK not seen"] += 1
        return ({sender: [("sent", "0")], **{n: [("ok", expected_frame(frame))] for n in receivers}},
                {sender: flipped(good, bit), **{n: good for n in receivers}})
    wire = sent[:bit + 1] + [1] * (len(sent) - bit - 1 + 12)
    results, ready = canref.follow_all(wire)
    places = [result[3] for result in results if result[3] is not None]
    if places not in ([], [slot]):
        return None
    if places:
        wire[slot] = 0
    events = {n: reported(results) for n in receivers}
    view = flipped(wire, bit)
    head = canref.c_encode(frame, 0, arbitration_only=True)
    stuff = is_stuff_bit(sent, bit)
    if sent[bit] and bit < len(head) and not stuff:
        # Looks like lost arbitration. The rest of the frame never comes: a stuff error, as a receiver.
        own, again = canref.follow_all(view)
        if ready > again + 1:                    # `again` is the third pause bit, its own start comes after it
            return None
        events[sender] = [("lost", None)] + reported(own) + [("sent", "1")]
        for n in receivers:
            events[n] = events[n] + [("ok", expected_frame(frame))]
        view, wire = (bits[:again + 1] + [1] * (again + 1 - len(bits)) + good for bits in (view, wire))
        stats["looks like lost arbitration, sent again later"] += 1
    else:
        kind = "stuff" if stuff and sent[bit] and bit < len(head) else "bit"
        events[sender] = [("stopped: " + kind, None)]
        stats[f"stopped with a {kind} error"] += 1
    return events, {sender: view, **{n: wire for n in receivers}}


def is_stuff_bit(wire, bit):
    run = 0
    for i, value in enumerate(wire[:-10]):       # the part before the CRC delimiter
        if run == 5:
            if i == bit:
                return True
            run = 1
        else:
            run = run + 1 if i and value == wire[i - 1] else 1
    return False


def check_bit_errors(exe, clocks, frames, rng, stats):
    """Every bit of these frames read wrong by the sender, one at a time."""
    rounds, want = [], []
    for k in range(frames):
        sender, (tbit, nodes) = turns_round(rng, clocks, CLOCK_PS)
        if k == 0:
            nodes[sender].frame = (0x001, 0, 0, 1, (0x55,))      # with recessive stuff bits in the id
        for bit in range(len(canref.c_encode(nodes[sender].frame, 1))):
            copy = [Node(node.period, node.out_ps, node.in_ps, node.frame) for node in nodes]
            copy[sender].flip = bit
            expected = bit_error_expected(sender, copy, stats)
            if expected:
                rounds.append((tbit, copy))
                want.append(expected)
    return len(rounds), differences("bit errors", simulate(exe, rounds), want)


# -------------------------------------------------------------------- demo

def demo():
    """Two nodes start together. Node 1 has the lower id, so node 0 goes quiet and receives."""
    exe = compile_bus(FPGA)
    frames = [(0x2C5, 0, 0, 1, (0xA5,)), (0x2C1, 0, 0, 1, (0x3C,))]
    delay = 2 * CLOCK_PS
    nodes = [Node(CLOCK_PS + 40, delay, delay, frames[0]), Node(CLOCK_PS - 40, delay, delay, frames[1]),
             Node(CLOCK_PS, 0, 0, off=True)]
    (events, _, times), = got = simulate(exe, [(FPGA.clocks * CLOCK_PS, nodes)], ("+WATCH", "+VCD"))
    bus = canref.Bus(2)
    for n in (0, 1):
        bus.send(n, frames[n])
    pins, width = times["pins"], 36 * 4
    print(FPGA)
    print(f"node 0 wants to send id {frames[0][0]:#x}, node 1 wants to send id {frames[1][0]:#x}. "
          "Each has its own clock and 4 clocks of delay to the other.")
    print("The pins, four signs per bit:  ▔ recessive  ▁ dominant\n")
    for label, pick in (("node 0 TX", lambda w: w[0][2]), ("node 1 TX", lambda w: w[0][1]), ("bus      ", lambda w: w[1])):
        print(f"{label} " + "".join("▔" if pick(w) == "1" else "▁" for w in pins[:width]))
    lost = next(i for i, (a, b) in enumerate(zip(*(canref.c_encode(f, 1) for f in frames))) if a != b)
    print("          " + "    " * lost + "^ bit " + f"{lost}: node 0 sends recessive, reads dominant and stops\n")
    for n in (0, 1):
        for what, frame in events[n]:
            text = {"lost": "lost arbitration", "sent": f"frame sent, acknowledged: {frame}"}.get(what)
            print(f"node {n}: " + (text or f"received id {frame[0]:#x}, data {frame[4]:#x}"))
    winners, _ = bus.step()
    print(f"mkm-can's bus simulator says: node {winners[0]} wins")
    finish(differences("demo", got, [follow_queue(dict(enumerate(frames)), [0, 1], [0, 1])[0]]))
    print("The whole run is in build/bus.vcd, for GTKWave.")


# ------------------------------------------------------ clocks and delay

def tolerance():
    """One sender, two receivers, clocks apart by a fixed amount, delay up to what Prop_Seg allows.

    At the limit that the formula gives, nothing may go wrong. Beyond it the table shows what happens.
    """
    problems = []
    quarters = [step / 400 for step in range(-10, 14)]
    for timing, offsets in ((SHORT, quarters), (FPGA, quarters), (SLOW, [-0.02, -0.01, 0, 0.01, 0.02])):
        rng = random.Random(f"tolerance {timing.clocks}")
        exe = compile_bus(timing)
        delay = int(timing.one_way() * CLOCK_PS / 2)
        limit = 2 * timing.tolerance()
        print(timing)
        print(f"  delay between two nodes {2 * delay / CLOCK_PS:.1f} clocks each way")
        print(f"  the formula allows {50 * limit:.2f} % for each oscillator, so two nodes may be {100 * limit:.2f} % apart")
        print("  sender's bit longer by: right frames")
        for apart in sorted([off for off in offsets if abs(abs(off) - limit) > 1e-9] + [-limit, limit]):
            count = 200 if abs(apart) == limit else 100 if timing.brp == 1 else 40
            rounds, want = [], []
            for _ in range(count):
                sender, frame = rng.randrange(NODES), random_frame(rng)
                nodes = [Node(2 * round(CLOCK_PS / 2 * (1 + (apart if n == sender else -apart) / 2)), delay, delay)
                         for n in range(NODES)]
                nodes[sender].frame = frame
                rounds.append((nodes[sender].period * timing.clocks, nodes))
                want.append(turns_expected(sender, nodes, collections.Counter()))
            got = simulate(exe, rounds)
            right = len(got) - sum(bool(round_differences(have, expected)) for have, expected in zip(got, want))
            at_limit = abs(apart) == limit
            print(f"    {100 * apart:+.2f} %: {right} of {count}" + "  <- the formula's limit" * at_limit, flush=True)
            if abs(apart) <= limit and right != count:
                problems.append(f"{timing}: {right} of {count} right at {100 * apart:+.2f} %")
    finish(problems)
    print("tolerance: nothing lost inside the formula's limits")


def one_check(number):
    """The checks run in parallel, so each has its own files and random numbers."""
    stats = collections.Counter()
    if number < 3:
        name = ("one sender, bits read wrong by receivers", "short spikes inside a frame", "the sender reads one bit wrong")[number]
        rng, exe = random.Random(name), compile_bus(SHORT, name=f"bus{number}")
        if number == 2:
            count, problems = check_bit_errors(exe, 16, 12, rng, stats)
        else:
            count = (1500, 500)[number]
            problems = (check_turns, check_spikes)[number](exe, 16, count, rng, stats)
    else:
        timing, count = ((SHORT, 3000), (FPGA, 2000), (SLOW, 200))[number - 3]
        name = f"arbitration, {timing}"
        problems = check_arbitration(compile_bus(timing, name="arbitration"), timing, count,
                                     random.Random(f"arbitration {timing.clocks}"), stats)
    return name, count, problems, stats


def main():
    problems = []
    with multiprocessing.Pool() as pool:
        for name, count, found, stats in pool.imap(one_check, range(6)):
            print(f"{name}: {count} rounds, {len(found)} differences")
            for key, value in sorted(stats.items()):
                print(f"  {value:6} {key}")
            sys.stdout.flush()
            problems += found[:8]
    finish(problems)
    print("bus: all the same")


if __name__ == "__main__":
    {"tolerance": tolerance, "demo": demo}.get(" ".join(sys.argv[1:]), main)()
