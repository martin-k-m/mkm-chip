#!/usr/bin/env python3
"""Our node and a CAN controller by somebody else on one bus: freecores/can, the OpenCores core by Igor Mohor.

  python3 tools/interop.py talk      frames both ways, ACK, arbitration, and bugs planted in our node
  python3 tools/interop.py errors    wrong bits
  python3 tools/interop.py each      each difference of the other core on its own, and its bus-off

It was written from 2002 to 2006 by other people, so it shares no author and no idea with our Verilog, with noderef.py or with
mkm-can. `make deps-interop` fetches it at a pinned commit. It is not in this repository (LGPL 2.1 or later). tb/tb_interop.v plays
the rounds: node 1 is the other core, node 0 and node 2 are ours.

What they do:
  talk      Clean frames in both directions and arbitration. Judged by the frames alone, without noderef.py, and also bit by bit.
            Nothing may differ.
  errors    The rounds of errors.py, with other seeds. For every bit of all three nodes: the level read, the pin and both counters.
            The other core does differ from CAN 2.0 in some places. FIXES names them, each with the rule in the Bosch
            text and a change of one line. With these changes nothing may differ, so nothing is left unexplained.
  each      Each change alone is taken away again, and then something must differ. And the other core gets to bus-off, stays silent
            and comes back.
"""
import collections
import multiprocessing
import os
import random
import re
import shutil
import subprocess
import sys

import canref
import errors
from canref import BUILD, ROOT
from compare import RTL, expected_frame, random_frame
from errors import NODES, Round, only_events, simulate

OTHER = os.path.join(ROOT, "deps", "freecores-can")
OURS = (0, 2)

# Where the other core differs from CAN 2.0: (name, rule, [(text that is there exactly once in its can_bsp.v, replacement)]).
# "B 3.2.5" is Part B of the Bosch text, chapter 3.2.5.
FIXES = [
    ("receive buffer: the byte counter is not cleared when a frame breaks off in its data or its CRC, so the next good frame has its bytes moved, "
     "or comes out with the data of the broken frame",
     "B 5: a frame without an error is valid, and its data is what was sent",
     [("else if (sample_point & go_rx_crc_lim)", "else if ((sample_point & go_rx_crc_lim) | go_rx_id1)")]),
    ("role: it counts as the transmitter for too long: after it lost arbitration, and in a frame of another node that follows its own "
     "without an idle bit. So it suspends as a receiver, takes a dominant last bit as an error, and counts errors on the wrong counter",
     "B 3.4: a unit is the transmitter of the message that it originates, until it loses arbitration. B 3.2.5, B 5 and rules 1 to 5 of B 8 ask for the role",
     [("else if (reset_mode | go_rx_idle | suspend & go_rx_id1)",
       "else if (reset_mode | go_rx_idle | go_rx_id1 & (~tx_state) | arbitration_lost)")]),
    ("late start: after a lost arbitration it does not join a frame that starts in the third pause bit",
     "B 3.2.5, note: a waiting node takes that bit as its start bit and sends its id next",
     [("else if (go_rx_idle | error_frame_ended)\n    arbitration_lost", "else if (go_rx_idle | error_frame_ended | go_rx_inter)\n    arbitration_lost")]),
    ("stuff bit in the id, sent recessive and read dominant: it takes that as lost arbitration too, and counts on as a receiver",
     "B 8, rule 3, exception 2: this is a stuff error of a transmitter. The general text on arbitration (B 2) could be read the other way, but the "
     "exception is the more specific rule",
     [("transmitter & sample_point & tx & arbitration_field & ~sampled_bit", "transmitter & sample_point & tx & arbitration_field & ~sampled_bit & ~bit_de_stuff")]),
    ("stuff bit right after RTR, sent recessive and read dominant: it counts nothing",
     "A 7, rule 3, exception 2: only a stuff bit before the RTR bit counts nothing. This rests on Part A. Part B alone is not clear",
     [("arbitration_field & sample_point & tx & (~sampled_bit)))", "arbitration_field & ~rx_ide & sample_point & tx & (~sampled_bit)))")]),
    ("passive flag: it counts dominant bits for rule 6 before the flag is over, and also when they are not in a row",
     "B 8, rule 6: the 8th consecutive dominant bit after the passive flag. B 3.2.3: the flag ends after 6 equal bits",
     [("((error_cnt1 == 3'd7) | (overload_cnt1",
       "((node_error_passive & error_frame ? passive_cnt == 3'h6 : error_cnt1 == 3'd7) | (overload_cnt1")]),
    ("suspend: if another node starts in the last of the 8 bits, it joins the arbitration with its own frame instead of receiving",
     "B 3.2.5: if another station starts during these 8 bits, the waiting one becomes receiver",
     [("(~suspend | (susp_cnt == 3'h7))", "(~suspend)"),
      ("(~suspend | (sample_point & (susp_cnt == 3'h7)))", "(~suspend | (sample_point & sampled_bit & (susp_cnt == 3'h7)))")]),
    ("error passive: when an overload frame breaks off the error frame that brings a counter to 128, it stays error active, and so it does not suspend",
     "B 8, rule 9: a node is error passive when a counter is at 128 or more",
     [("(error_frame_ended | go_error_frame | (~reset_mode)", "(error_frame_ended | go_error_frame | go_overload_frame | (~reset_mode)")]),
    ("receive buffer: a sender that finds an error at its last CRC bit stores its own broken frame as a received one, if an overload frame breaks off "
     "the error frame",
     "B 5: a frame is valid only if there is no error until the last but one bit",
     [("go_rx_inter & id_ok & (~error_frame_ended) &", "go_rx_inter & id_ok & (~error_frame_ended) & (~overload_frame_ended) &")]),
    ("error passive: when dominant bits after an overload flag bring a counter to 128 (rule 6), it stays error active, and so it does not suspend",
     "B 8, rules 6 and 9: a node is error passive when a counter is at 128 or more",
     [("(~reset_mode) & reset_mode_q) & (~node_bus_off))", "(~reset_mode) & reset_mode_q | overload_frame_ended) & (~node_bus_off))")]),
]
EVERY = tuple(range(len(FIXES)))
# 8 and 10 are one missing step, that the state is not looked at again in an overload frame, met in two ways. Change 10 would repair 8 too. So to
# show 8, change 10 is left out as well, and only rounds that differ then, but not with change 8 in place, count.
ALSO_WITHOUT = {7: (9,)}

# Bugs in our node, sender and receiver alike, so that two copies of it would agree: (name, [(file, text, replacement)])
BUGS = [
    ("another CRC polynomial", [("can_crc15.v", "15'h4599", "15'h4589")]),
    ("a stuff bit after 6 equal bits", [("can_txser.v", "(run == 3'd5)", "(run == 3'd6)"), ("can_bsp.v", "is_stuff   = (run == 3'd5)", "is_stuff   = (run == 3'd6)")]),
    ("end of frame one bit short", [("can_bsp.v", "state <= S_EOF;\n                        count <= 6'd6;", "state <= S_EOF;\n                        count <= 6'd5;")]),
    ("error delimiter one bit long", [("can_bsp.v", "state <= S_DELIM;\n                            count <= 6'd6;", "state <= S_DELIM;\n                            count <= 6'd7;")]),
]


# ------------------------------------------------------------------ build and play

def change(text, old, new, name):
    if text.count(old) != 1:
        sys.exit(f"interop: {name}: the text is there {text.count(old)} times: {old!r}")
    return text.replace(old, new)


def compile_tb(name, clocks=32, fixes=(), bug=None):
    """Both cores have a can_btl and a can_bsp, so ours get other names here. The files of the other core stay as they are, but for can_bsp.v
    when `fixes` is not empty."""
    folder = os.path.join(BUILD, f"interop_{name}")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    sources = []
    for path in RTL:
        with open(os.path.join(ROOT, path)) as f:
            text = f.read()
        for file, old, new in BUGS[bug][1] if bug is not None else ():
            if os.path.basename(path) == file:
                text = change(text, old, new, BUGS[bug][0])
        sources.append(os.path.join(folder, os.path.basename(path)))
        with open(sources[-1], "w") as f:
            f.write(re.sub(r"\bcan_(btl|bsp)\b", r"mkm_can_\1", text))
    rtl = os.path.join(OTHER, "rtl", "verilog")
    for file in sorted(os.listdir(rtl)):
        path = os.path.join(rtl, file)
        if file == "can_bsp.v" and fixes:
            with open(path, encoding="latin-1") as f:
                text = f.read()
            for number in fixes:
                for old, new in FIXES[number][2]:
                    text = change(text, old, new, FIXES[number][0])
            path = os.path.join(folder, "other_bsp.v")
            with open(path, "w", encoding="latin-1") as f:
                f.write(text)
        if file.endswith(".v") and file != "can_defines.v":
            sources.append(path)
    exe = os.path.join(folder, "tb")
    # Verilog-2005: the other core has a port called `do`, a keyword of SystemVerilog
    subprocess.run(["iverilog", "-g2005", f"-Ptb_interop.N={clocks}", "-s", "tb_interop", "-I", rtl, "-I", os.path.join(OTHER, "bench", "verilog"),
                    "-o", exe] + sources + [os.path.join(ROOT, "tb", "tb_interop.v")], check=True)
    return exe


def bits_of(items):
    return [item for item in items if len(item) == 7]


def frames_of(items):
    return [item[1] for item in items if item[0] == "ok"]


def sent_by(items):
    return items.count(("sent", "1"))


def difference(one, have):
    """The first difference to the reference, or None. For the other core: level, pin, both counters, and the frames received and sent.

    Not compared for it: the state error passive itself, which it changes at the end of an error frame and not at the error, and everything after
    its bus-off, where it needs help from software. What it does as a passive node is compared: its flags, and how long it waits.
    """
    if have["bus"]:
        return f"{one.label}: {have['bus'][:3]}"
    want = [one.want(n) if one.on[n] else [] for n in range(NODES)]
    if not one.exact:                            # clocks apart: the pauses differ, what happens does not
        for n in range(NODES):
            a, b = only_events(have[n]), only_events(want[n])
            if (a != b) if n != 1 else (frames_of(a) != frames_of(b) or sent_by(a) != sent_by(b)):
                return f"{one.label}: node {n}: got {a}, wanted {b}"
        return None
    off = next((k for k, line in enumerate(bits_of(want[1])) if line[6]), None)
    for n in range(NODES):
        a, b = bits_of(have[n]), bits_of(want[n])
        if n == 1:
            a, b = ([line[:2] + (0,) + line[3:5] + (0, 0) for line in lines] for lines in (a, b))
        errors.take_over(a, b, one.starts[n])
        if a[:off] != b[:off]:
            k = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            return f"{one.label}: node {n}, bit {k} (read, pin, role, TEC, REC, passive, off): got {a[k:k + 1]}, wanted {b[k:k + 1]}"
        if off is None:
            a, b = only_events(have[n]), only_events(want[n])
            if (a != b) if n != 1 else (frames_of(a) != frames_of(b) or sent_by(a) != sent_by(b)):
                return f"{one.label}: node {n}: got {a}, wanted {b}"
    return None


# ------------------------------------------------------------------ talk

def flags(items):
    """How many flags of 6 or more dominant bits this node sent. Inside a frame stuffing never allows 6."""
    return len(re.findall("0{6,}", "".join(str(line[1]) for line in bits_of(items))))


def talk(job):
    """No reference: who sent what, and what did the others get? Then also bit by bit."""
    kind, part, exe, count = job
    rng = random.Random(f"interop {kind} {part}")
    stats, problems, rounds = collections.Counter(), [], []
    for k in range(count):
        if kind == "one way":                    # two nodes, so that every ACK comes from the other design
            frames = [random_frame(rng, 15) if n == k % 2 else None for n in range(NODES)]
            on = (1, 1, 0)
        elif kind == "two rivals":
            frames, on = errors.rivals(rng, 2) + [None], (1, 1, 0)
        else:
            frames, on = errors.rivals(rng, 3), (1, 1, 1)
        rounds.append(Round(f"{kind} {part}.{k} {frames}", frames, on=on, delays=errors.delays(rng)))
    got = simulate(exe, rounds, f"talk{kind.replace(' ', '')}{part}", True)
    if len(got) != count:
        return kind, stats, [f"{kind}: {len(got)} rounds of {count}"]
    for one, have in zip(rounds, got):
        order = sorted((n for n in range(NODES) if one.frames[n]), key=lambda n: canref.c_encode(one.frames[n], 0, arbitration_only=True)
                       if one.frames[n][3] <= 8 else [])
        for n in range(NODES):
            if not one.on[n]:
                continue
            wanted = [expected_frame(one.frames[m]) for m in order if m != n]
            if frames_of(have[n]) != wanted or sent_by(have[n]) != int(n in order) or flags(have[n]):
                problems.append(f"{one.label}: node {n} got {only_events(have[n])}")
                break
        else:
            for m in order:
                who = "the other core" if m == 1 else "our node"
                stats[f"{'extended' if one.frames[m][1] else 'standard'} frames sent by {who}, received and acknowledged"] += 1
            if len(order) > 1:
                stats[f"first arbitration won by {'the other core' if order[0] == 1 else 'our node'}"] += 1
            text = difference(one, have)
            if text:
                problems.append(text)
    stats["rounds"] = count
    return kind, stats, problems


# ------------------------------------------------------------------ errors

RULE6 = "counter reaches 128 in an overload frame"
CUT = "error frame broken off by an overload frame"
EARLY = "start in the third pause bit or in suspend"
# (check of errors.py, or EARLY, CUT or RULE6, parts)
CHECKS = (("one wrong bit", 5), ("wrong bits at random", 4), ("wrong bits at a chosen place", 2), ("own clocks", 2),
          ("counters and wrong bits at random", 2), ("chosen place, error-passive nodes", 2), ("stuff bits around RTR", 1), ("lone node", 1),
          ("broken transmitter", 1), ("stuck bus", 2), (EARLY, 3), (CUT, 2), (RULE6, 1))
SHORT = (EARLY, CUT, RULE6, "wrong bits at random", "wrong bits at a chosen place", "chosen place, error-passive nodes", "stuff bits around RTR")     # to try each change


def counters_the_other_core_takes(rng, original=errors.some_counters):
    """Writing 255 to its transmit counter means bus-off, as in an SJA1000. tb_interop writes one more than wanted."""
    counters = list(original(rng))
    counters[1] = (min(counters[1][0], 253), counters[1][1])
    return tuple(counters)


errors.some_counters = counters_the_other_core_takes


def early_starts(rng, count):
    """A dominant bit in the third bit of the first pause, or in one of the 8 bits in which an error-passive sender must wait. All nodes
    read it, or only one. After the pause a node with a request must join. In suspend it must receive, also when it has a frame to repeat."""
    for k in range(count):
        who = rng.choice([(1, 1, 1), (1, 1, 1), (1, 0, 0), (0, 1, 0)])
        if k % 2:
            place, skip, frames, first = "pause 3", 0, errors.requests(rng), None
            counters = rng.choice([((0, 0),) * 3, errors.some_counters(rng)])
        else:                                    # a frame that breaks off, so that it is sent again
            place, skip, counters = "suspend", rng.choice([7, 7, rng.randrange(8)]), ((130, 0),) * 3
            sender, first = rng.choice([1, 1, 0]), rng.randrange(20, 40)
            frames = [random_frame(rng) if n == sender else None for n in range(NODES)]
        state = {"left": skip}

        def wrong(at, nodes, wire, place=place, who=who, first=first, state=state):
            if at == first:
                return (1, 1, 1)
            if state["left"] < 0 or not any(node.where == place for node in nodes):
                return (0, 0, 0)
            state["left"] -= 1
            return who if state["left"] < 0 else (0, 0, 0)
        yield Round(f"start bit in {place}, bit {skip + 1}, round {k}", frames, wrong, delays=errors.delays(rng), counters=counters)


def cut_error_frames(rng, count):
    """The sender reads a bit wrong, and then a dominant bit is read in the last bit of the error delimiter. That calls for an overload
    frame. Half of the first errors are at the last CRC bit. The transmit counter of the sender starts close to 128 or at 0."""
    for k in range(count):
        frame, sender = random_frame(rng), rng.choice([0, 1, 1])
        size = len(canref.c_encode(frame, 1))
        first = size - rng.choice([11, 12]) if k % 2 else rng.randrange(1, size - 12)     # 11 bits follow the CRC, or a stuff bit is there too
        who, state = rng.choice([(1, 1, 1), (1, 0, 0), (0, 1, 0)]), {"hit": False}

        def wrong(at, nodes, wire, first=first, sender=sender, who=who, state=state):
            if at == first:
                return tuple(int(n == sender) for n in range(NODES))
            if at < first or state["hit"] or not any(node.where == "delimiter 8" for node in nodes):
                return (0, 0, 0)
            state["hit"] = True
            return who
        yield Round(f"{CUT}, first error at bit {first} of {size}, round {k}", [frame if n == sender else None for n in range(NODES)], wrong,
                    delays=errors.delays(rng), counters=tuple((rng.choice([0, rng.randint(118, 127)]) if n == sender else 0, 0) for n in range(NODES)))


def overload_to_passive(rng, count):
    """An error, an overload frame in the last bit of its delimiter, and then the bus stays dominant. The 14th dominant bit in a row counts 8 (rule 6)
    and brings the transmit counter of the sender to 128 or more, inside the overload frame. Before its next try it must wait for the pause and 8 bits more."""
    for k in range(count):
        frame, sender = random_frame(rng), rng.choice([0, 1, 1])
        first, length = rng.randrange(1, len(canref.c_encode(frame, 1)) - 12), rng.randrange(14, 21)
        state = {"until": None}

        def wrong(at, nodes, wire, first=first, sender=sender, length=length, state=state):
            if at == first:
                return tuple(int(n == sender) for n in range(NODES))
            if state["until"] is None and nodes[sender].where == "delimiter 8":
                state["until"] = at + length
            return (int(state["until"] is not None and at <= state["until"] and wire),) * NODES
        yield Round(f"{RULE6}, round {k}", [frame if n == sender else None for n in range(NODES)], wrong,
                    delays=errors.delays(rng), counters=tuple((rng.randint(112, 119) if n == sender else 0, 0) for n in range(NODES)))


def with_errors(job):
    """Play the same rounds on every simulation in `exes`."""
    name, part, exes = job
    stats = collections.Counter()
    if name in (EARLY, CUT, RULE6):
        rounds = list({EARLY: early_starts, CUT: cut_error_frames, RULE6: overload_to_passive}[name](random.Random(f"interop {name} {part}"), 60))
    else:
        rounds, _ = errors.rounds_for(name, 1000 + part, True, collections.Counter())
    out = {}
    for label, exe in exes.items():
        got = simulate(exe, rounds, f"{name.replace(' ', '_')}{part}", True)
        problems = [text for text in map(difference, rounds, got) if text] if len(got) == len(rounds) else [f"{len(got)} rounds of {len(rounds)}"]
        out[label] = problems
        if label != "as it is" or len(got) != len(rounds):
            continue
        for one, have in zip(rounds, got):       # from the log of the simulation, not from the reference
            if one.on[1] and flags(have[1]) and any(flags(have[n]) for n in OURS if one.on[n]):
                stats["rounds in which both designs sent error or overload flags"] += 1
            if name != "one wrong bit":
                continue
            who = "the other core" if one.sender == 1 else "our node"
            receivers = [n for n in range(NODES) if n != one.sender]
            counts = [frames_of(have[n]).count(expected_frame(one.frame)) for n in receivers]
            if sent_by(have[one.sender]) != 1 or min(counts) < 1 or max(counts) > 2:
                damaged = [n for n, count in zip(receivers, counts) if count < 1]
                same_head = damaged == [1] and sent_by(have[one.sender]) == 1 and max(counts) <= 2 and any(f[:4] == expected_frame(one.frame)[:4] for f in frames_of(have[1]))
                stats["frames that the other core takes as good with wrong data (difference 1)" if same_head else "frames lost"] += 1
            else:
                again = flags(have[one.sender]) or any(flags(have[n]) for n in receivers)
                stats[f"frames of {who} delivered" + (" after a flag" if again else ", the wrong bit did no harm")] += 1
    stats["rounds"] = len(rounds)
    stats["bits compared, all nodes together"] = sum(len(lines) for one in rounds if one.exact for lines in one.lines)
    return name, stats, out


# ------------------------------------------------------------------ bus-off

def bus_off(exe):
    """The other core cannot pull the bus low any more. It must get to bus-off and stay silent. The driver then ends its reset
    mode, and it must come back after 128 groups of 11 recessive bits (rule 12) and send its frame. Counted from the log."""
    problems, groups, rng = [], collections.Counter(), random.Random("interop bus-off")
    rounds = []
    for k in range(12):
        frames, state = [random_frame(rng, 1), (0x7FF, 0, 0, 1, (k,)), random_frame(rng, 1)], {"off": False}

        def dumb(at, nodes, state=state):
            state["off"] |= nodes[1].where == "off"
            return (0, int(at > 0 and not state["off"]), 0)
        rounds.append(Round(f"bus-off {k}", frames, dumb=dumb, recover=int(k % 4 != 3), delays=errors.delays(rng), bits=4500))
    for one, have in zip(rounds, simulate(exe, rounds, "busoff", True)):
        lines = bits_of(have[1])
        off = [k for k, line in enumerate(lines) if line[6]]
        if not off or any(lines[k][1] == 0 for k in off):
            problems.append(f"{one.label}: not off, or not silent")
        elif one.recover:
            back = off[-1] + 1
            start = next((k for k in range(back, len(lines)) if lines[k][1] == 0), None)
            groups[sum(len(part) // 11 for part in "".join(str(line[0]) for line in lines[off[0]:back]).split("0"))] += 1
            groups[f"its next start bit is {start - back if start else 'never'} bits later"] += 1
            if back == len(lines) or sent_by(have[1]) != 1 or any(frames_of(have[n])[-1:] != [expected_frame(one.frames[1])] for n in OURS):
                problems.append(f"{one.label}: did not come back, or its frame did not arrive")
        elif len(lines) != off[-1] + 1:
            problems.append(f"{one.label}: came back without being asked")
    return groups, problems


# ------------------------------------------------------------------ the receive buffer

def old_data(exe):
    """Fault 1 at its worst. The frame of node 0 breaks off in its CRC, and node 0 goes bus-off. So the next frame is another one, from node 2, with
    another id and the same length. Judged by the frames alone: the other core gives out the new id with all the data of the broken frame."""
    rng, rounds = random.Random("interop old data"), []
    for k in range(20):
        size, low = rng.randint(1, 4), rng.randrange(0x7F0)
        first, second = ((ident, 0, 0, size, tuple(rng.randrange(256) for _ in range(size))) for ident in (low, rng.randrange(low + 1, 0x7FF)))
        bit = len(canref.c_encode(first, 1)) - 22                # one of the first CRC bits
        rounds.append(Round(f"old data {k}", [first, None, second], lambda at, _, __, bit=bit: (int(at == bit), 0, 0),
                            counters=((250, 0), (0, 0), (0, 0)), delays=errors.delays(rng)))
    seen = collections.Counter()
    for one, have in zip(rounds, simulate(exe, rounds, "olddata", True)):
        first, second = one.frames[0], one.frames[2]
        got = frames_of(have[1])
        seen["the new id with the data of the broken frame" if got == [expected_frame(second[:4] + first[4:])]
             else "the new frame as it was sent" if got == [expected_frame(second)] else "something else"] += 1
    return seen


# ------------------------------------------------------------------ all

def build(job):
    return compile_tb(**job)


def build_all(pool, jobs):
    return dict(zip((job["name"] for job in jobs), pool.map(build, jobs)))


def show(name, stats, problems):
    print(f"{name}: {stats.pop('rounds', 0)} rounds, {len(problems)} differences")
    for key, value in sorted(stats.items()):
        print(f"  {value:8} {key}")
    for text in problems[:5]:
        print("  DIFFERENT", text[:500])
    sys.stdout.flush()


def check_talk(pool):
    """The other core as it is. No reference needed: who sent what, and what arrived?"""
    bad = []
    exe = build_all(pool, [dict(name="asis"), dict(name="asis16", clocks=16)] + [dict(name=f"bug{k}", clocks=16, bug=k) for k in range(len(BUGS))])
    for clocks, name in ((32, "asis"), (16, "asis16")):
        total = collections.defaultdict(lambda: (collections.Counter(), []))
        for kind, stats, problems in pool.imap(talk, [(kind, f"{part}_{clocks}", exe[name], 100)
                                                      for kind in ("one way", "two rivals", "three rivals") for part in range(5)]):
            total[kind][0].update(stats)
            total[kind][1].extend(problems)
        for kind, (stats, problems) in total.items():
            show(f"{kind}, {clocks} clocks per bit", stats, problems)
            bad += problems
    print("Bugs planted in our node, sender and receiver alike. Rounds in which the other core shows them:")
    for k, (name, _) in enumerate(BUGS):
        seen = len(talk(("one way", f"bug{k}", exe[f"bug{k}"], 40))[2])
        seen += len(with_errors(("wrong bits at a chosen place", 0, {"as it is": exe[f"bug{k}"]}))[2]["as it is"])
        print(f"  {name}: {seen or 'MISSED'}")
        if not seen:
            bad.append(name)
    return bad


def check_errors(pool):
    """The other core as it is, and with the lines of FIXES changed. Rounds with many wrong bits play at 32 clocks per bit, because at 16
    a few can differ by the bit timing, also with our nodes alone (errors.dense())."""
    bad, jobs = [], []
    exe = build_all(pool, [dict(name=f"{name}{clocks}", clocks=clocks, fixes=fixes) for name, fixes in (("asis", ()), ("fixed", EVERY)) for clocks in (16, 32)])
    for name, parts in CHECKS:
        clocks = 32 if name in errors.DENSE else 16
        for part in range(parts):
            exes = {"as it is": exe[f"asis{clocks}"], "changed": exe[f"fixed{clocks}"]}
            if part == 0 and clocks == 16:
                exes["changed, 32 clocks per bit"] = exe["fixed32"]
            jobs.append((name, part, exes))
    total = collections.defaultdict(lambda: (collections.Counter(), collections.defaultdict(list)))
    for name, stats, out in pool.imap(with_errors, jobs):
        total[name][0].update(stats)
        for label, problems in out.items():
            total[name][1][label] += problems
    rounds = different = 0
    for name, (stats, out) in total.items():
        rounds, different = rounds + stats["rounds"], different + len(out["as it is"])
        stats["rounds that differ with the other core as it is"] = len(out["as it is"])
        problems = out["changed"] + out["changed, 32 clocks per bit"]
        show(name, stats, problems)
        bad += problems
    print(f"together: {different} of {rounds} rounds differ with the other core as it is, {len(bad)} with the changes")
    return bad


def check_each(pool):
    """Is every change needed? Without it alone, rounds must differ."""
    bad = []
    exe = build_all(pool, [dict(name="asis16", clocks=16), dict(name="fixed16", clocks=16, fixes=EVERY)] + [dict(name=f"without{k}", clocks=16, fixes=tuple(n for n in EVERY if n != k and n not in ALSO_WITHOUT.get(k, ()))) for k in EVERY])
    found = {k: {name: [] for name in SHORT} for k in EVERY}
    for name, _, out in pool.imap(with_errors, [(name, 0, {k: exe[f"without{k}"]}) for name in SHORT for k in EVERY]):
        for k, problems in out.items():
            found[k][name] = problems
    for k, others in ALSO_WITHOUT.items():
        for name in SHORT:
            known = {text.split(": node")[0] for other in others for text in found[other][name]}
            found[k][name] = [text for text in found[k][name] if text.split(": node")[0] not in known]
    print("Where the other core differs from CAN 2.0. All changes of FIXES are made but one:")
    for k, (what, rule, _) in enumerate(FIXES):
        all_of_it = [text for problems in found[k].values() for text in problems]
        where = ", ".join(f"{len(problems)} of '{name}'" for name, problems in found[k].items() if problems)
        print(f"  {k + 1}. {what}\n     {rule}\n     without this change {len(all_of_it)} rounds differ: {where or 'NONE'}")
        if all_of_it:
            print(f"     for example {all_of_it[0][:420]}")
        else:
            bad.append(f"change {k + 1} is not needed")
    before, after = dict(old_data(exe["asis16"])), dict(old_data(exe["fixed16"]))
    print(f"A frame breaks off in its CRC and another one follows. The other core as it is gives out {before}, with the changes {after}")
    if before != {"the new id with the data of the broken frame": 20} or after != {"the new frame as it was sent": 20}:
        bad.append("old data: not as described")
    groups, problems = bus_off(exe["asis16"])
    print(f"Bus-off of the other core as it is: 12 rounds, {len(problems)} problems. Groups of 11 recessive bits until it was back: {dict(groups)}")
    return bad + problems


def main():
    with multiprocessing.Pool() as pool:
        bad = {"talk": check_talk, "errors": check_errors, "each": check_each}[sys.argv[1]](pool)
    for text in bad[:20]:
        print("DIFFERENT", text[:300])
    if bad:
        sys.exit(f"interop {sys.argv[1]}: {len(bad)} differences")
    print(f"interop {sys.argv[1]}: ok")


if __name__ == "__main__":
    main()
