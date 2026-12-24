#!/usr/bin/env python3
"""Errors on a bus with three nodes, bit by bit against a reference in Python (noderef.py).

  python3 tools/errors.py          all checks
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
N = 16                                           # clocks per bit
CODES = {"0": "bit", "1": "stuff", "2": "form", "3": "crc", "4": "ack"}
IDLE_FRAME = (0, 0, 0, 0, ())
MOST = 8000                                      # bits in one round


class Round:
    """The settings of one round, and what the reference says about it."""

    def __init__(self, label, frames, wrong=lambda k, nodes, wire: (0, 0, 0), dumb=lambda k: (0, 0, 0), counters=((0, 0),) * 3,
                 recover=0, on=(1, 1, 1), bits=None, delays=None, periods=(CLOCK_PS,) * 3, exact=True):
        self.label, self.frames, self.on, self.exact = label, frames, on, exact
        self.nodes = [Node(frames[n], *counters[n], recover, confine=False) if on[n] else None for n in range(NODES)]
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
        self.lines, self.flips, self.wire = play(self.nodes, length, aimed, dumb)
        self.dumb = [[dumb(k)[n] for k in range(len(self.wire))] for n in range(NODES)]
        text = [str(len(self.wire))]
        for n in range(NODES):
            ident, ext, rtr, dlc, data = frames[n] or IDLE_FRAME
            out, back = delays[n] if delays else (0, 0)
            text.append(f"{on[n]} {periods[n]} {out} {back} {recover} {counters[n][0]} {counters[n][1]} {int(frames[n] is not None)} "
                        f"{ident:x} {ext} {rtr} {dlc:x} {data_word(data):x} {number(self.flips[n]):x} {number(self.dumb[n]):x}")
        self.text = "\n".join(text) + "\n"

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


def compile_tb(rtl_dir=ROOT, name="err"):
    os.makedirs(BUILD, exist_ok=True)
    exe = os.path.join(BUILD, name)
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", f"-Ptb_err.N={N}", "-s", "tb_err", "-o", exe]
                   + [os.path.join(rtl_dir, path) for path in RTL] + [os.path.join(ROOT, "tb", "tb_err.v")], check=True)
    return exe


def simulate(exe, rounds, tag):
    """For each round {node: list like Round.want()}."""
    vectors, log = f"{exe}.{tag}.in", f"{exe}.{tag}.out"
    with open(vectors, "w") as f:
        f.writelines(one.text for one in rounds)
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


def differences(exe, rounds, tag, stats=None):
    got = simulate(exe, rounds, tag)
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

def delays(rng, part=1):
    """From each node to the wire and back, up to the 1.5 clocks one way that this bit timing allows (see bus.py).

    Rounds with many wrong bits use half of that. When flags of several nodes follow each other and some of their
    bits are read wrong, the nodes sync to different edges, and with the full delay one of them can then read one bit too
    many or too few. That happened in 3 of 4,000 rounds, in none with half the delay and in none without delay.
    So it is a limit of the bit timing. The reference has no clocks and cannot follow it.
    """
    most = int(CLOCK_PS * 3 // 4 * part)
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
        yield Round(f"random round {k}", requests(rng), wrong, delays=delays(rng, 0.5), **more)


# Places in the frame, as noderef.py names them. Each is aimed at on purpose, for the sender and for a receiver.
PLACES = (["crc delimiter", "ack", "ack delimiter", "after the flag"] + [f"end of frame {i}" for i in range(1, 8)]
          + [f"delimiter {i}" for i in range(2, 9)] + ["idle", "error flag", "overload flag"] + [f"pause {i}" for i in (1, 2, 3)])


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
    return list(own_clocks(rng, 40 if small else 400)), []


CHECKS = (("one wrong bit", 5), ("wrong bits at random", 5), ("wrong bits at a chosen place", 2), ("own clocks", 2))


def one_job(job):
    name, part, exe, small = job
    stats = collections.Counter()
    rounds, problems = rounds_for(name, part, small, stats)
    problems += differences(exe, rounds, f"{name.replace(' ', '_')}{part}", stats)
    stats["rounds"] = len(rounds)
    stats["bits compared, all nodes together"] = sum(len(lines) for one in rounds if one.exact for lines in one.lines)
    for one in rounds:
        for node in one.nodes:
            for _, what, _ in node.events if node else ():
                stats[f"event {what}"] += 1
    return name, stats, problems


def run_all(exe, small, pool):
    """{check: (statistics, differences)}"""
    jobs = [(name, part, exe, small) for name, parts in CHECKS for part in range(1 if small else parts)]
    out = {name: (collections.Counter(), []) for name, _ in CHECKS}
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
    ("delimiter: does not wait for the end of the other flags", BSP, "S_AFTER: if (bit_val) begin", "S_AFTER: begin"),
    ("delimiter: 7 bits", BSP, "count <= 6'd6;\n                    end\n                    S_DELIM", "count <= 6'd5;\n                    end\n                    S_DELIM"),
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


def mutants():
    missed = []
    with multiprocessing.Pool() as pool:
        if any(problems for _, problems in run_all(compile_tb(), True, pool).values()):
            sys.exit("errors mutants: the design itself fails")
        for number, (name, *_) in enumerate(MUTANTS):
            exe = plant(number)
            if not exe:
                sys.exit(f"{name}: the text is not there exactly once")
            seen = [f"{check} {len(problems)}" for check, (_, problems) in run_all(exe, True, pool).items() if problems]
            print(f"{name:64} {', '.join(seen) or 'MISSED'}", flush=True)
            if not seen:
                missed.append(name)
    print(f"errors mutants: {len(MUTANTS) - len(missed)} of {len(MUTANTS)} planted bugs caught")
    if missed:
        sys.exit(f"missed: {missed}")


def main():
    bad = []
    with multiprocessing.Pool() as pool:
        for name, (stats, problems) in run_all(compile_tb(), False, pool).items():
            print(f"{name}: {stats.pop('rounds')} rounds, {len(problems)} differences")
            for key, value in sorted(stats.items()):
                print(f"  {value:8} {key}")
            sys.stdout.flush()
            for text in problems[:6]:
                print("  DIFFERENT", text[:400])
            bad += problems
            empty = [key for key in PLACES if name == "wrong bits at a chosen place" and not stats[f"place {key}"]]
            if empty:
                bad.append(f"never reached: {empty}")
                print("  NEVER REACHED", empty)
    if bad:
        sys.exit(f"errors: {len(bad)} differences")
    print("errors: all the same")


if __name__ == "__main__":
    mutants() if sys.argv[1:] == ["mutants"] else main()
