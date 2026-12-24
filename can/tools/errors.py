#!/usr/bin/env python3
"""Errors on a bus with three nodes, bit by bit against a reference in Python (noderef.py).

  python3 tools/errors.py          all checks but the next one
  python3 tools/errors.py dense    rounds with many wrong bits in several nodes
  python3 tools/errors.py mutants  plant bugs; every one must be noticed

Each node reads its own bits wrong. The reference plays a round first. Then tb/tb_err.v plays it on three Verilog
nodes, with own delays and clock phases. For every node and every bit these must be the same: the bit read, the
tx pin, the role, both counters, both states, and what the node reports after that bit.
"""
import collections
import multiprocessing
import os
import random
import shutil
import subprocess
import sys

import canref
import compare
from canref import BUILD, ROOT
from compare import CLOCK_PS, RTL, data_word, expected_frame, logged_frame, random_frame, rivals
from noderef import Node, play

NODES = 3
N = 16                                           # quanta per bit, and clocks per bit with prescaler 1
CODES = {"0": "bit", "1": "stuff", "2": "form", "3": "crc", "4": "ack"}
IDLE_FRAME = (0, 0, 0, 0, ())
MOST = 8000                                      # bits in one round


class Round:
    """The settings of one round, and what the reference says about it."""

    def __init__(self, label, frames, wrong=lambda k, nodes, wire: (0, 0, 0), dumb=lambda k, nodes: (0, 0, 0), counters=((0, 0),) * 3,
                 recover=0, on=(1, 1, 1), bits=None, delays=None, periods=(CLOCK_PS,) * 3, exact=True):
        self.label, self.frames, self.on, self.exact = label, frames, on, exact
        self.nodes = [Node(frames[n], *counters[n], recover) if on[n] else None for n in range(NODES)]
        quiet = 0

        def length(k, nodes):
            nonlocal quiet
            done = all(node is None or (node.where in ("idle", "off") and node.out) for node in nodes)
            quiet = quiet + 1 if done else 0
            return bits or (k if quiet > 12 or k >= MOST else k + 1)

        def aimed(k, nodes, wire):
            """Wrong bits, but not in a start bit that two nodes send: who of them is faster would then matter."""
            starts = [n for n, node in enumerate(nodes) if node and node.where == "idle" and not node.out]
            if len(starts) > 1:
                for n in starts:
                    self.starts[n].add(k)
                return (0, 0, 0)
            return wrong(k, nodes, wire)

        self.starts = [set() for _ in range(NODES)]
        self.lines, self.flips, self.dumb, self.wire = play(self.nodes, length, aimed, dumb)
        self.counters, self.recover, self.periods, self.delays = counters, recover, periods, delays or ((0, 0),) * NODES

    def text(self, with_delay=True):
        """The lines for the testbench."""
        on, periods, counters, recover, frames = self.on, self.periods, self.counters, self.recover, self.frames
        text = [str(len(self.wire))]
        for n in range(NODES):
            ident, ext, rtr, dlc, data = frames[n] or IDLE_FRAME
            out, back = self.delays[n] if with_delay else (0, 0)
            text.append(f"{on[n]} {periods[n]} {out} {back} {recover} {counters[n][0]} {counters[n][1]} {int(frames[n] is not None)} "
                        f"{ident:x} {ext} {rtr} {dlc:x} {data_word(data):x} {number(self.flips[n]):x} {number(self.dumb[n]):x}")
        return "\n".join(text) + "\n"

    def want(self, n):
        """What the log must hold for node n: lines of bits, and the events after them."""
        out, events = [], collections.defaultdict(list)
        for at, what, frame in self.nodes[n].events:
            events[at].append((what, frame))
        for k, line in enumerate(self.lines[n]):
            out.append(line)
            out += events[k]
        return out


def number(bits):
    return sum(bit << k for k, bit in enumerate(bits))


def compile_tb(rtl_dir=ROOT, name="err", clocks=N, prescaler=1):
    os.makedirs(BUILD, exist_ok=True)
    exe = os.path.join(BUILD, name)
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", f"-Ptb_err.N={clocks}", f"-Ptb_err.BRP={prescaler}", "-s", "tb_err", "-o", exe]
                   + [os.path.join(rtl_dir, path) for path in RTL] + [os.path.join(ROOT, "tb", "tb_err.v")], check=True)
    return exe


def simulate(exe, rounds, tag, with_delay):
    """For each round {node: list like Round.want()}."""
    vectors, log = f"{exe}.{tag}.in", f"{exe}.{tag}.out"
    with open(vectors, "w") as f:
        f.writelines(one.text(with_delay) for one in rounds)
    try:
        subprocess.run(["vvp", "-n", exe, f"+IN={vectors}", f"+OUT={log}"], check=True, timeout=1500, stdout=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return []
    out, now = [], collections.defaultdict(list)
    with open(log) as f:
        for line in f:
            word, *rest = line.split()
            if word == "B":
                read, tx, role = rest[1]
                item = (level(read), level(tx), level(role), int(rest[2]) if rest[2].isdigit() else rest[2],
                        int(rest[3]) if rest[3].isdigit() else rest[3], level(rest[4][0]), level(rest[4][1]))
            elif word == "R":
                item = ("ok", logged_frame(rest[1:]))
            elif word == "E":
                item = (CODES.get(rest[1], "?"), None)
            elif word == "X":
                item = ("stopped: " + CODES.get(rest[1], "?"), None)
            elif word == "L":
                item = ("lost", None)
            elif word == "T":
                item = ("sent", rest[1])
            elif word == "NEXT":
                out.append(now)
                now = collections.defaultdict(list)
                continue
            else:
                now["bus"].append(word)
                continue
            now[int(rest[0])].append(item)
    os.remove(log)
    os.remove(vectors)
    return out


def level(char):
    return {"0": 0, "1": 1}.get(char, char)


def only_events(items):
    return [item for item in items if len(item) == 2]


def first_difference(got, want):
    k = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
    bits = sum(len(item) == 7 for item in want[:k])
    return f"at bit {bits}: got {got[k:k + 1]}, wanted {want[k:k + 1]}"


def take_over(got, want, starts):
    """In the reference all nodes that may start do it in the same clock. In the Verilog a node that is some clocks
    behind can read the start bit of another one before it sends its own. Then it takes that one, as CAN wants.
    Only the pin differs, in that one bit. Changes `want` there and returns how often it happened."""
    count = bit = 0
    for k, item in enumerate(want):
        if len(item) != 7:
            continue
        if bit in starts and k < len(got) and got[k] == item[:1] + (1,) + item[2:]:
            want[k] = got[k]
            count += 1
        bit += 1
    return count


def differences(exe, rounds, tag, stats=None, with_delay=True):
    got = simulate(exe, rounds, tag, with_delay)
    if len(got) != len(rounds):
        return [f"{len(got)} rounds, wanted {len(rounds)}"]
    problems = []
    for one, have in zip(rounds, got):
        if have["bus"]:
            problems.append(f"{one.label}: {have['bus'][:3]}")
        for n in range(NODES):
            if not one.on[n]:
                continue
            a, b = have[n], one.want(n)
            taken = take_over(a, b, one.starts[n])
            if stats is not None:
                stats["start bits taken over from a faster node"] += taken
            if not one.exact:                    # clocks apart: the pauses differ, what happens does not
                a, b = only_events(a), only_events(b)
            if a != b:
                problems.append(f"{one.label}: node {n}: {first_difference(a, b)}")
                break
    return problems


# ------------------------------------------------------------------ rounds

def delays(rng):
    """From each node to the wire and back, up to the 1.5 clocks one way that this bit timing allows (see bus.py).

    dense() says what they do to rounds with many wrong bits.
    """
    most = CLOCK_PS * 3 // 4
    return [(rng.randrange(most), rng.randrange(most)) for _ in range(NODES)]


def one_wrong_bit(rng, frames, extra):
    """Every bit of a frame, and the `extra` bits after it, read wrong: by all, by the sender, by one receiver."""
    for k in range(frames):
        sender, frame = rng.randrange(NODES), random_frame(rng, rng.choice([1, 2, 8]))
        size = len(canref.c_encode(frame, 1))
        requests = [frame if n == sender else None for n in range(NODES)]
        receiver = rng.choice([n for n in range(NODES) if n != sender])
        for who, nodes in (("all", (0, 1, 2)), ("the sender", (sender,)), ("a receiver", (receiver,))):
            for bit in range(1, size + extra):
                flips = tuple(int(n in nodes) for n in range(NODES))
                one = Round(f"frame {k} {frame}, sender {sender}, bit {bit} of {size} wrong for {who}", requests,
                            lambda at, _, __, bit=bit, flips=flips: flips if at == bit else (0, 0, 0), delays=delays(rng))
                one.sender, one.frame, one.size, one.bit, one.who = sender, frame, size, bit, who
                yield one


def delivery(one, stats):
    """No frame may be lost, and a receiver gets a frame twice only when CAN itself does that.

    This looks at the wanted events only, so it is a check of the reference. The Verilog must then do the same.
    """
    problems = []
    events = [only_events(one.want(n)) for n in range(NODES)]
    if events[one.sender].count(("sent", "1")) != 1:
        problems.append(f"{one.label}: not sent once: {events[one.sender]}")
    # The receivers take the frame at the last but one bit. If the sender finds an error there or later, it repeats.
    late = any(at in (one.size - 2, one.size - 1) and what == "stopped: bit" for at, what, _ in one.nodes[one.sender].events)
    for n in range(NODES):
        if n != one.sender:
            count = events[n].count(("ok", expected_frame(one.frame)))
            stats["received twice"] += count == 2
            if count == 0 or count > 2 or (count == 2 and not late):
                problems.append(f"{one.label}: node {n} got the frame {count} times")
    return problems


def requests(rng):
    senders = rng.choice([1, 2, 3])
    frames = rivals(rng, senders) + [None] * (NODES - senders)
    rng.shuffle(frames)
    return frames


def many_wrong_bits(rng, count, **more):
    """1 to 3 requests, and wrong bits in bursts, each node its own."""
    for k in range(count):
        rate = rng.choice([0.004, 0.01, 0.03, 0.1])
        until = rng.choice([80, 200, 400])
        together = rng.random() < 0.3

        def wrong(at, _, __, rate=rate, until=until, together=together):
            if at == 0 or at > until:
                return (0, 0, 0)
            if together:
                return (int(rng.random() < rate),) * 3
            return tuple(int(rng.random() < rate) for _ in range(NODES))
        yield Round(f"random round {k}", requests(rng), wrong, delays=delays(rng), **more)


# Places in the frame, as noderef.py names them. Each is aimed at on purpose, for the sender and for a receiver.
PLACES = (["crc delimiter", "ack", "ack delimiter", "after the flag"] + [f"end of frame {i}" for i in range(1, 8)]
          + [f"delimiter {i}" for i in range(2, 9)] + ["idle", "error flag", "overload flag", "passive flag", "suspend"] + [f"pause {i}" for i in (1, 2, 3)])


def aimed(rng, count, places, stats, **more):
    """A first error somewhere, if the place needs one, then a wrong bit exactly at this place."""
    for place in places:
        for k in range(count):
            node, skip = rng.randrange(NODES), rng.randrange(6 if place.endswith(" flag") and "after" not in place else 1)
            first = rng.randrange(1, 40) if "flag" in place or "delimiter " in place or place == "idle" else None
            state = {"skip": skip, "hit": False}
            also = rng.choice([(node,), (node,), (0, 1, 2)])
            frames = requests(rng)
            if place == "idle":                  # the start bit of the second try, sent by one node only
                frames = [frame if n == node else None for n, frame in enumerate([random_frame(rng)] * NODES)]
                also = (node,)
            before = "pause 1" if place == "overload flag" else None

            def wrong(at, nodes, wire, place=place, node=node, first=first, state=state, also=also, before=before):
                if at == 0:
                    return (0, 0, 0)
                if before:
                    if nodes[node].where == before and not state.get("began"):
                        state["began"] = True
                        return tuple(int(n == node) for n in range(NODES))
                elif at == first:
                    return tuple(int(n == node) for n in range(NODES))
                if nodes[node] and nodes[node].where == place and not state["hit"]:
                    if state["skip"]:
                        state["skip"] -= 1
                    else:
                        state["hit"] = True
                        return tuple(int(n in also) for n in range(NODES))
                return (0, 0, 0)
            one = Round(f"wrong bit at {place}, node {node}, {k}", frames, wrong, delays=delays(rng), **more)
            stats[f"place {place}"] += state["hit"]
            yield one


def some_counters(rng):
    """Counters close to the places where something changes, or far from them."""
    return tuple((rng.choice([0, 0, rng.randrange(256), rng.randint(118, 130), rng.randint(236, 255)]),
                  rng.choice([0, 0, rng.randrange(136), rng.randint(118, 130)])) for _ in range(NODES))


def counters_at_random(rng, count):
    """Wrong bits at random, and every node starts with counters of its own. Half of the rounds come back from bus-off."""
    for _ in range(count):
        yield from many_wrong_bits(rng, 1, counters=some_counters(rng), recover=rng.randrange(2))


def lone_node(rng, count):
    """Nobody answers. The node tries for ever, and its transmit counter stops at 128 (rule 3, exception 1)."""
    for k in range(count):
        n = rng.randrange(NODES)
        yield Round(f"lone node {k}", [random_frame(rng, 1) if m == n else None for m in range(NODES)],
                    on=[int(m == n) for m in range(NODES)], bits=4000)


def broken_transmitter(rng, count):
    """A node cannot pull the bus low any more. It must get to bus-off, and the others go on.

    Then its transmitter works again. In most rounds it comes back after 128 groups of 11 recessive bits and sends its
    frame. In every third round it reads some dominant bits on the way.
    """
    for k in range(count):
        n = rng.randrange(NODES)
        frames = [random_frame(rng, 1) for _ in range(NODES)]
        frames[n] = (0x7FF, 0, 0, 1, (k & 255,))        # the highest id, so the others send first
        state = {"off": False}

        def dumb(at, nodes, n=n, state=state):
            state["off"] |= nodes[n].where == "off"
            return tuple(int(m == n and at > 0 and not state["off"]) for m in range(NODES))

        def wrong(at, nodes, wire, n=n, k=k, pick=random.Random(k)):
            hit = k % 3 == 0 and nodes[n].where == "off" and pick.random() < 0.02
            return tuple(int(m == n and hit) for m in range(NODES))
        recover = int(k % 4 != 3)
        one = Round(f"broken transmitter {k}", frames, wrong, dumb, recover=recover, delays=delays(rng), bits=4500)
        one.victim, one.back = n, recover
        yield one


def stuff_bits_near_rtr():
    """A recessive stuff bit of the sender, read as dominant: before the RTR bit it counts nothing, after it 8.

    The numbers come from rule 3 and its exception 2 in Part A of the Bosch text, not from the reference.
    """
    for frame in ((0x010, 0, 0, 1, (0x55,)), (0x7F0, 0, 0, 0, ()), (0x0AAAAA10, 1, 0, 0, ()), (0x1FFFFFF0, 1, 0, 1, (0x0F,))):
        wire, rtr = canref.c_encode(frame, 1), canref.rtr_bit(frame)
        run, places = 1, []
        for i in range(1, rtr + 2):
            if run == 5:
                run = 1
                places += [i] if wire[i] else []
            else:
                run = run + 1 if wire[i] == wire[i - 1] else 1
        for bit in places:
            for sender in range(NODES):
                one = Round(f"stuff bit {bit} of {frame} wrong for the sender, RTR is bit {rtr}",
                            [frame if n == sender else None for n in range(NODES)],
                            lambda at, _, __, bit=bit, sender=sender: tuple(int(at == bit and n == sender) for n in range(NODES)))
                one.sender, one.after = sender, bit > rtr
                yield one


def stuck_bus(rng, count):
    """The bus is dominant for some time, for all nodes (rule 6)."""
    for k in range(count):
        first, length = rng.randrange(1, 120), rng.choice([rng.randrange(6, 40), rng.randrange(40, 400)])
        yield Round(f"stuck bus {k}, {length} bits from bit {first}", requests(rng),
                    lambda at, _, wire, first=first, length=length: (int(first <= at < first + length and wire),) * NODES,
                    counters=some_counters(rng) if k % 2 else ((0, 0),) * 3, delays=delays(rng), recover=1)


def own_clocks(rng, count):
    """One wrong bit in the first frame, and the clocks of the nodes up to 0.6 % off, the limit of this bit timing."""
    for k in range(count):
        frames = requests(rng)
        node, bit = rng.randrange(NODES), rng.randrange(1, 60)
        yield Round(f"own clocks, round {k}", frames,
                    lambda at, _, __, node=node, bit=bit: tuple(int(at == bit and n == node) for n in range(NODES)),
                    delays=delays(rng), exact=False, periods=[2 * round(CLOCK_PS / 2 * (1 + rng.uniform(-0.006, 0.006))) for _ in range(NODES)])


# ------------------------------------------------------------------ checks

def rounds_for(name, part, small, stats):
    rng = random.Random(f"{name} {part}")
    if name == "one wrong bit":
        rounds = list(one_wrong_bit(rng, 1 if small else 5, 14))
        problems = [text for one in rounds for text in delivery(one, stats)]
        return rounds, problems
    if name == "wrong bits at random":
        return list(many_wrong_bits(rng, 100 if small else 800)), []
    if name == "wrong bits at a chosen place":
        return list(aimed(rng, 3 if small else 12, PLACES, stats)), []
    if name == "own clocks":
        return list(own_clocks(rng, 40 if small else 400)), []
    if name == "counters and wrong bits at random":
        return list(counters_at_random(rng, 150 if small else 800)), []
    if name == "chosen place, error-passive nodes":
        passive = ((130, 0), (128, 128), (0, 128))
        return list(aimed(rng, 3 if small else 12, PLACES, stats, counters=passive)), []
    if name == "stuff bits around RTR":
        rounds, problems = list(stuff_bits_near_rtr()), []
        for one in rounds:
            most = max(line[3] for line in one.lines[one.sender])
            if most != (8 if one.after else 0):
                problems.append(f"{one.label}: transmit counter {most}")
            stats["after RTR, counts 8" if one.after else "before RTR, counts nothing"] += 1
        return rounds, problems
    if name == "lone node":
        rounds = list(lone_node(rng, 1 if small else 6))
        problems = []
        for one in rounds:                       # the numbers of rule 3, not taken from the reference
            for lines in one.lines:
                counts = [line[3] for line in lines]
                steps = list(dict.fromkeys(counts))
                if lines and steps != list(range(0, 129, 8)):
                    problems.append(f"{one.label}: transmit counter {steps}")
                stats["tries"] += sum(what == "stopped: ack" for node in one.nodes if node for _, what, _ in node.events)
        return rounds, problems
    if name == "broken transmitter":
        rounds, problems = list(broken_transmitter(rng, 4 if small else 12)), []
        for one in rounds:
            off = [k for k, line in enumerate(one.lines[one.victim]) if line[6]]
            read = "".join(str(one.lines[one.victim][k][0]) for k in off)
            if not off or (one.back and (off[-1] == len(one.wire) - 1 or one.nodes[one.victim].frame)):
                problems.append(f"{one.label}: not off, or not back")
            elif one.back:                       # rule 12, counted here a second time, after the bit with the wish
                groups = sum(len(part) // 11 for part in read[1:].split("0"))
                if groups != 128 or not read.endswith("1" * 11):
                    problems.append(f"{one.label}: back after {groups} groups")
                stats["came back after 128 groups"] += 1
            else:
                stats["not asked to come back, and stayed off"] += off[-1] == len(one.wire) - 1
        return rounds, problems
    return list(stuck_bus(rng, 40 if small else 300)), []


CHECKS = (("one wrong bit", 5), ("wrong bits at random", 5), ("wrong bits at a chosen place", 2), ("own clocks", 2),
          ("counters and wrong bits at random", 6), ("chosen place, error-passive nodes", 2), ("stuff bits around RTR", 1), ("lone node", 1),
          ("broken transmitter", 2), ("stuck bus", 2))


DENSE = ("wrong bits at random", "counters and wrong bits at random")


def dense_job(job):
    name, part, exes = job
    rounds, _ = rounds_for(name, part, False, collections.Counter())
    return len(rounds), [differences(exe, rounds, f"dense{DENSE.index(name)}{part}") for exe in exes]


def dense():
    """The rounds with many wrong bits in several nodes, with the longest delays that 16 clocks per bit allow.

    The reference has no clocks: all nodes read a bit at the same moment. Real nodes do not. The way from one node to the
    next takes the delay of the wire and about 3 clocks inside the nodes. When flags of several nodes follow each other and
    some bits are read wrong, the nodes sync to different edges and can end up more than a phase segment apart. Then one
    of them reads one bit too few or too many. The case that was looked at bit by bit: a node that is late reads one idle
    bit less, because the start bit of the next frame comes just before its sample point.
    So the protocol is compared at 32 clocks per bit, where the same delays are a smaller part of a bit. There every bit must be
    the same. At 16 clocks per bit the rounds that differ are counted.
    """
    exes = [compile_tb(name=f"err_dense{clocks}", clocks=clocks) for clocks in (16, 32)]
    jobs = [(name, part, exes) for name, parts in CHECKS if name in DENSE for part in range(parts)]
    count, found = 0, [[], []]
    with multiprocessing.Pool() as pool:
        for rounds, problems in pool.imap(dense_job, jobs):
            count += rounds
            for total, more in zip(found, problems):
                total += more
    for clocks, problems in zip((16, 32), found):
        print(f"{clocks} clocks per bit, up to 1.5 clocks of delay each way: {len(problems)} of {count} rounds differ")
        for text in problems[:6]:
            print("  DIFFERENT", text[:300])
    if found[1] or len(found[0]) > count / 200:
        sys.exit("errors: more than the bit timing explains")


def one_job(job):
    name, part, exe = job
    stats = collections.Counter()
    rounds, problems = rounds_for(name, part, False, stats)
    problems += differences(exe, rounds, f"{name.replace(' ', '_')}{part}", stats)
    stats["rounds"] = len(rounds)
    stats["bits compared, all nodes together"] = sum(len(lines) for one in rounds if one.exact for lines in one.lines)
    for one in rounds:
        for lines in one.lines:
            for before, line in zip(lines, lines[1:]):
                stats["became error passive"] += line[5] > before[5]
                stats["became error active again"] += line[5] < before[5] and not before[6]
                stats["became bus-off"] += line[6] > before[6]
                stats["came back from bus-off"] += line[6] < before[6]
        for node in one.nodes:
            for _, what, _ in node.events if node else ():
                stats[f"event {what}"] += 1
    return name, stats, problems


def run_all(exe, pool):
    """{check: (statistics, differences)}"""
    jobs = [(name, part, exe) for name, parts in CHECKS if name not in DENSE for part in range(parts)]
    out = {name: (collections.Counter(), []) for name, _ in CHECKS if name not in DENSE}
    for name, stats, problems in pool.imap(one_job, jobs):
        out[name][0].update(stats)
        out[name][1].extend(problems)
    return out


BSP, NODE = "rtl/can_bsp.v", "rtl/can_node.v"
# (name, file, text that is there exactly once, replacement)
MUTANTS = [
    ("flag: 5 bits long", BSP, "quiet ? 6'd7 : 6'd5", "quiet ? 6'd7 : 6'd4"),
    ("flag: 7 bits long", BSP, "quiet ? 6'd7 : 6'd5", "quiet ? 6'd7 : 6'd6"),
    ("flag: never sent", BSP, " | send_flag);", ");"),
    ("flag: a bit error inside it is ignored", BSP, "wire sent_0_read_1 = ~tx & bit_val;", "wire sent_0_read_1 = ~tx & bit_val & (state != S_FLAG);"),
    ("delimiter: does not wait for the end of the other flags", BSP, "if (bit_val) begin\n                            state <= S_DELIM;", "if (1'b1) begin\n                            state <= S_DELIM;"),
    ("delimiter: 7 bits", BSP, "state <= S_DELIM;\n                            count <= 6'd6;", "state <= S_DELIM;\n                            count <= 6'd5;"),
    ("delimiter: a dominant bit is ignored", BSP, "~(quiet & (state == S_DELIM))", "(state != S_DELIM)"),
    ("overload: no answer to a dominant bit in the pause", BSP, "S_INTER: overload = ~bit_val & ~field_end;", "S_INTER: ;"),
    ("overload: no answer to a dominant last bit", BSP, "overload = ~bit_val & field_end;", "overload = 1'b0;"),
    ("overload: counts as an error", BSP, "S_INTER: overload = ~bit_val & ~field_end;", "S_INTER: wrong = ~bit_val & ~field_end;"),
    ("ACK: a missing one is no error", BSP, "wrong = is_tx & bit_val & ~quiet;", "wrong = 1'b0;"),
    ("ACK: a receiver takes a missing one as an error", BSP, "wrong = is_tx & bit_val & ~quiet;", "wrong = bit_val & ~quiet;"),
    ("CRC: the flag comes at once and not after the ACK delimiter", BSP, "S_CRC_DELIM: begin\n                    wrong = ~bit_val;", "S_CRC_DELIM: begin\n                    wrong = ~bit_val | ~crc_ok;"),
    ("retry: the frame is dropped after an error", NODE, "(tx_err & cfg_quiet)", "tx_err"),
    ("retry: the frame is sent again without an error", NODE, "if (tx_done |", "if ((tx_done & cfg_quiet) |"),
    ("role: forgotten at an error", BSP, "(is_tx | own_start) & ~quiet;", "1'b0;"),
    ("last bit: the sender does not check it", BSP, "wire sent_1_read_0 = is_tx & in_frame", "wire sent_1_read_0 = is_tx & in_frame & ~((state == S_EOF) & field_end)"),
    ("start bit: a wrong one is ignored", BSP, "wire sent_0_read_1 = ~tx & bit_val;", "wire sent_0_read_1 = ~tx & bit_val & (state != S_IDLE);"),
    ("rule 1: the ACK of a receiver, read as recessive, is no error", BSP, "wire sent_0_read_1 = ~tx & bit_val;", "wire sent_0_read_1 = ~tx & bit_val & (state != S_ACK);"),
    ("rule 2: also after an overload flag", BSP, "fresh <= wrong;", "fresh <= 1'b1;"),
    ("rule 2: every dominant bit after the flag", BSP, "                        fresh <= 1'b0;\n", ""),
    ("rule 3: a missing ACK is any error", BSP, "fc_no_ack      = (state == S_ACK) & is_tx;", "fc_no_ack      = 1'b0;"),
    ("rule 3: a stuff error in the id is any error", BSP, "fc_arb_stuff   = is_stuff & sent_1_read_0 & arbitration;", "fc_arb_stuff   = 1'b0;"),
    ("rule 3: exception 2 also for a stuff bit after RTR", BSP, "((state == S_IDE) & ~is_stuff)", "(state == S_IDE)"),
    ("rules 4 and 5: an error in the flag is any error", BSP, "fc_in_flag     = (state == S_FLAG);", "fc_in_flag     = 1'b0;"),
    ("rule 6: 7 dominant bits after an active flag", BSP, "// 6 dominant bits\n                        state <= S_AFTER;\n                        count <= 6'd7;", "\n                        state <= S_AFTER;\n                        count <= 6'd6;"),
    ("rule 6: 7 dominant bits after a passive flag", BSP, "// 6 equal bits\n                        state <= S_AFTER;\n                        count <= 6'd7;", "\n                        state <= S_AFTER;\n                        count <= 6'd6;"),
    ("rule 6: only once", BSP, "count <= 6'd7;           // 8 dominant", "count <= 6'd63;          // 8 dominant"),
    ("rule 7: a sent frame counts at the ACK", BSP, "(is_tx & (state == S_EOF) & field_end)", "(is_tx & (state == S_ACK))"),
    ("rule 8: a received frame counts at its end", BSP, "(~is_tx & (state == S_ACK) & crc_ok)", "(~is_tx & (state == S_EOF) & (count == 6'd1))"),
    ("rule 9: a passive node sends an active flag", BSP, "(wrong & passive) ? S_PASSIVE_FLAG : S_FLAG", "S_FLAG"),
    ("passive flag: over after 6 bits, equal or not", BSP, "if ((bit_val == last) & (run == 3'd5)) begin", "if (field_end) begin"),
    ("passive flag: only recessive bits count", BSP, "if ((bit_val == last) & (run == 3'd5)) begin", "if (bit_val & last & (run == 3'd5)) begin"),
    ("passive node: overload flag is passive too", BSP, "(wrong & passive)", "passive"),
    ("passive node: gives no ACK", BSP, "& crc_ok & ~is_tx;", "& crc_ok & ~is_tx & ~passive;"),
    ("suspend: missing", BSP, "(is_tx & passive) ? S_SUSPEND : S_IDLE", "S_IDLE"),
    ("suspend: also for a receiver", BSP, "(is_tx & passive) ? S_SUSPEND : S_IDLE", "passive ? S_SUSPEND : S_IDLE"),
    ("suspend: 7 bits", BSP, "is_tx <= is_tx & passive;\n                            count <= 6'd7;", "is_tx <= is_tx & passive;\n                            count <= 6'd6;"),
    ("suspend: joins a frame of another node", BSP, "pending & ~(is_tx & passive);", "pending;"),
    ("suspend: does not hear another node", BSP, "S_SUSPEND: begin                 // 8 bits\n                        if (!bit_val) begin", "S_SUSPEND: begin\n                        if (1'b0) begin"),
    ("bus-off: goes on as a receiver", BSP, "            if (bus_off) begin\n                state <= S_OFF;", "            if (1'b0) begin\n                state <= S_OFF;"),
    ("bus-off: the frame is lost", NODE, "(tx_err & cfg_quiet)", "(tx_err & cfg_quiet) | bus_off"),
]


def plant(number):
    """A copy of rtl/ with one bug. Returns its simulation, or None if the text is not there exactly once."""
    _, path, old, new = MUTANTS[number]
    copy = os.path.join(BUILD, f"err_mutant{number}")
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "rtl"), os.path.join(copy, "rtl"))
    with open(os.path.join(copy, path)) as f:
        text = f.read()
    if text.count(old) != 1:
        return None
    with open(os.path.join(copy, path), "w") as f:
        f.write(text.replace(old, new))
    return compile_tb(copy, f"err_mutant{number}_tb")


ROUNDS = {}                                      # the rounds for the planted bugs, made once for all of them


def try_mutant(number):
    exe = plant(number)
    return [(name, len(differences(exe, rounds, "mutant", with_delay=name not in DENSE))) for name, rounds in ROUNDS.items()] if exe else None


def mutants():
    for name, _ in CHECKS:
        rounds, problems = rounds_for(name, 0, True, collections.Counter())
        if problems or differences(compile_tb(), rounds, "clean", with_delay=name not in DENSE):
            sys.exit(f"errors mutants: the design itself fails: {name}")
        ROUNDS[name] = rounds
    missed = []
    with multiprocessing.Pool() as pool:
        for (name, *_), counts in zip(MUTANTS, pool.imap(try_mutant, range(len(MUTANTS)))):
            if counts is None:
                sys.exit(f"{name}: the text is not there exactly once")
            seen = [f"{check} {count}" for check, count in counts if count]
            print(f"{name:64} {', '.join(seen) or 'MISSED'}", flush=True)
            if not seen:
                missed.append(name)
    print(f"errors mutants: {len(MUTANTS) - len(missed)} of {len(MUTANTS)} planted bugs caught")
    if missed:
        sys.exit(f"missed: {missed}")


def prescaler_job(job):
    name, prescaler, exe = job
    rounds, problems = rounds_for(name, 0, True, collections.Counter())
    return prescaler, len(rounds), problems + differences(exe, rounds, name.replace(" ", "_"))


def prescalers():
    """A small part of all rounds, the ones with many wrong bits too, with 2 and 4 clocks per quantum."""
    exes = {prescaler: compile_tb(name=f"err_prescaler{prescaler}", prescaler=prescaler) for prescaler in (2, 4)}
    jobs = [(name, prescaler, exe) for prescaler, exe in exes.items() for name, _ in CHECKS]
    count, bad, found = collections.Counter(), collections.Counter(), []
    with multiprocessing.Pool() as pool:
        for prescaler, rounds, problems in pool.imap(prescaler_job, jobs):
            count[prescaler] += rounds
            bad[prescaler] += len(problems)
            found += problems
    for prescaler, rounds in count.items():
        print(f"prescaler {prescaler}, 16 quanta per bit: {rounds} rounds, {bad[prescaler]} differences", flush=True)
    for text in found[:6]:
        print("  DIFFERENT", text[:400])
    return found


def main():
    bad = prescalers()
    with multiprocessing.Pool() as pool:
        for name, (stats, problems) in run_all(compile_tb(), pool).items():
            print(f"{name}: {stats.pop('rounds')} rounds, {len(problems)} differences")
            for key, value in sorted(stats.items()):
                print(f"  {value:8} {key}")
            sys.stdout.flush()
            for text in problems[:6]:
                print("  DIFFERENT", text[:400])
            bad += problems
            reach = {"wrong bits at a chosen place": [key for key in PLACES if key not in ("passive flag", "suspend")],
                     "chosen place, error-passive nodes": ["passive flag", "suspend"]}.get(name, [])
            empty = [key for key in reach if not stats[f"place {key}"]]
            if empty:
                bad.append(f"never reached: {empty}")
                print("  NEVER REACHED", empty)
    if bad:
        sys.exit(f"errors: {len(bad)} differences")
    print("errors: all the same")


if __name__ == "__main__":
    {"mutants": mutants, "dense": dense}.get(" ".join(sys.argv[1:]), main)()
