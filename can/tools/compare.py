#!/usr/bin/env python3
"""Compare the Verilog CAN node with mkm-can's C encoder and decoder, bit by bit.

  python3 tools/compare.py            everything at 16 clocks per bit, and less at 12 and 25
  python3 tools/compare.py tolerance  how far may two bit rates be apart, in good frames without delay?

Needs iverilog, gcc and deps/mkm-can (make deps). Exits with 1 on any difference.
"""
import collections
import os
import random
import subprocess
import sys

import canref
from canref import BUILD, ROOT

RTL = [f"rtl/{name}.v" for name in ("can_crc15", "can_btl", "can_txser", "can_bsp", "can_fce", "can_node")]
CODES = {"0": "bit", "1": "stuff", "2": "form", "3": "crc", "4": "ack"}
CLOCK_PS = 10_000


# ---------------------------------------------------------------- simulation

def compile_tb(clocks, rtl_dir=ROOT, name="tb"):
    exe = os.path.join(BUILD, f"{name}_{clocks}")
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", f"-Ptb_can.N={clocks}", "-s", "tb_can", "-o", exe]
                   + [os.path.join(rtl_dir, path) for path in RTL] + [os.path.join(ROOT, "tb", "tb_can.v")], check=True)
    return exe


def simulate(exe, mode, lines):
    """Run the testbench on these input lines and return the lines of its log."""
    vectors, log = f"{exe}.{mode}.in", f"{exe}.{mode}.out"
    with open(vectors, "w") as f:
        f.write("\n".join(lines) + "\n")
    try:
        subprocess.run(["vvp", "-n", exe, f"+MODE={mode}", f"+IN={vectors}", f"+OUT={log}"],
                       check=True, timeout=1500, stdout=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return ["TIMEOUT"]
    with open(log) as f:
        return f.read().splitlines()


# ------------------------------------------------------------------- frames

def random_byte(rng):
    # long runs of equal bits are what stuffing is about, so make them common
    return rng.choice([0x00, 0xFF, 0x0F, 0xF0, 0x1F, 0xE0, 0x07, 0xC1, rng.randrange(256), rng.randrange(256)])


def random_frame(rng, max_dlc=8):
    ext, rtr, dlc = rng.randrange(2), int(rng.random() < 0.2), rng.randint(0, max_dlc)
    width = 29 if ext else 11
    any_id = rng.randrange(1 << width)
    sparse = any_id & rng.randrange(1 << width) & rng.randrange(1 << width)
    ident = rng.choice([any_id, any_id, sparse, 0, (1 << width) - 1])
    data = () if rtr else tuple(random_byte(rng) for _ in range(min(dlc, 8)))
    return ident, ext, rtr, dlc, data


def data_word(data):
    return sum(byte << (8 * i) for i, byte in enumerate(data))


def tx_line(frame, ack_at):
    ident, ext, rtr, dlc, data = frame
    return f"{ident:x} {ext} {rtr} {dlc:x} {data_word(data):x} {ack_at}"


def logged_frame(words):
    ident, ext, rtr, dlc, data = words
    if "x" in "".join(words).lower():
        return "undefined bits"
    return int(ident, 16), int(ext), int(rtr), int(dlc, 16), int(data, 16)


def expected_frame(frame):
    return frame[:4] + (data_word(frame[4]),)


# ------------------------------------------------ direction 1: Verilog sends

def check_tx(exe, clocks, frames, rng):
    """Every bit on the bus must be the bit that mkm-can's encoder puts there."""
    lines, want = [], []
    for frame in frames:
        ack = rng.randrange(2)
        wire = canref.build(frame, ack)
        if frame[3] <= 8 and wire != canref.c_encode(frame, ack):
            sys.exit(f"build() and mkm-can disagree about {frame}")
        lines.append(tx_line(frame, len(wire) - 9 if ack else -1))
        want.append((wire, ack))
    log = simulate(exe, "tx", lines)
    problems = [] if log[-1:] == ["END"] else ["tx: no end of simulation"]
    records = [line.split() for line in log if line.startswith("T ")]
    if len(records) != len(frames):
        problems.append(f"tx: {len(records)} frames sent, wanted {len(frames)}")
    for k, (record, (wire, ack)) in enumerate(zip(records, want)):
        n, bits, acked, crooked, gap = int(record[1]), record[2], record[3], int(record[4]), int(record[5])
        if bits[-n:] != "".join(map(str, wire)):
            problems.append(f"tx: frame {k} {frames[k]}: wrong bits on the bus")
        elif acked != str(ack):
            problems.append(f"tx: frame {k}: ACK reported as {acked}, wanted {ack}")
        elif crooked:
            problems.append(f"tx: frame {k}: {crooked} edges inside a bit")
        elif k and gap != 3 * clocks:
            problems.append(f"tx: frame {k}: {gap} clocks after the frame before, wanted {3 * clocks}")
    return problems


# --------------------------------------------- direction 2: Verilog receives

def rx_vectors(rng, good, damaged, lenient, exhaustive, overload):
    """List of (kind, wire bits)."""
    out = []
    for _ in range(good):
        out.append(("good", canref.c_encode(random_frame(rng), rng.randrange(2))))
    for _ in range(lenient):                     # right CRC, but bits that mkm-can never sends
        frame = random_frame(rng, 15)
        out.append(("unusual", canref.build(frame, rng.randrange(2), srr=rng.randrange(2),
                                            r1=rng.randrange(2), r0=rng.randrange(2))))
    for _ in range(exhaustive):                  # every single bit of these frames, one at a time
        wire = canref.c_encode(random_frame(rng), rng.randrange(2))
        for i in range(len(wire)):
            out.append(("1 bit flipped", wire[:i] + [1 - wire[i]] + wire[i + 1:]))
    for _ in range(damaged):
        wire = canref.c_encode(random_frame(rng), rng.randrange(2))
        if rng.random() < 0.3:
            # Not more than 6 recessive bits: a longer pause would look like an idle bus.
            start, value = rng.randrange(len(wire)), rng.randrange(2)
            for i in range(start, min(len(wire), start + rng.randint(2, 6 if value else 12))):
                wire[i] = value
            out.append(("bus stuck for some bits", wire))
        else:
            for i in rng.sample(range(len(wire)), rng.randint(2, 5)):
                wire[i] ^= 1
            out.append(("2 to 5 bits flipped", wire))
    for _ in range(overload):                    # dominant bits soon after a good frame
        wire = canref.c_encode(random_frame(rng), rng.randrange(2))
        wire[-1] = rng.randrange(2)
        out.append(("dominant bits after the frame", wire + [1] * rng.randint(0, 9) + [0] * rng.randint(1, 6)))
    rng.shuffle(out)
    return out


def check_references(vectors, stats):
    """mkm-can and follow() must agree wherever follow() has no note. Returns the expected results."""
    want, problems = [], []
    for kind, wire in vectors:
        results, ready = canref.follow_all(wire)
        want.append(([result[:4] for result in results], ready))
        stats["bit strings with more than one result"] += len(results) > 1
        verdict, at, frame, _, notes = results[0]
        start = wire.index(0)
        c_verdict, c_read, c_frame = canref.c_decode(wire[start:])
        same = c_verdict == verdict and c_frame == frame
        if verdict == "stuff" and same:
            same = start + c_read - 1 == at      # and at the same bit
        if notes:
            stats["with a note"] += 1
            stats["with a note, and mkm-can says something else"] += not same
            if verdict == "ok" and c_verdict == "ok":
                problems.append(f"mkm-can takes a frame it should refuse: {notes}")
            if notes == ["CRC and CRC delimiter both wrong"] and c_verdict != "crc":
                problems.append(f"the CRC is wrong, but mkm-can says {c_verdict}")
            for note in notes:
                stats[f"note: {note}"] += 1
        else:
            stats["compared with mkm-can"] += 1
            stats[f"mkm-can says {c_verdict}"] += 1
            if not same:
                problems.append(f"the references disagree: {verdict} {c_verdict} {frame} {c_frame}")
        stats[f"{kind}: all"] += 1
        stats[f"{kind}: {verdict}"] += 1
    return want, problems


def rx_lines(vectors, want, clocks, rng, spread, noise=True):
    """Give each vector a bit time (off by up to `spread`), a pause and a random phase.

    With noise, some get a short dominant pulse in the pause. Others get one falling edge that is
    1 clock further off than a resync can correct at once, with an otherwise exact bit time.
    """
    lines = []
    for (_, wire), (_, ready) in zip(vectors, want):
        period = round(clocks * CLOCK_PS * (1 + rng.uniform(-spread, spread)))
        # Often the next frame starts at the first bit where it may, also after an error.
        extra = rng.choice([0, 0, 0, 1, 2, 5, 12])
        gap = max(2, ready - len(wire)) + extra
        glitch = 3 if noise and extra >= 5 and rng.random() < 0.3 else 0
        before_edge = [i for i in range(len(wire) - 1) if wire[i] == 1 and wire[i + 1] == 0]
        step_bit, step = -1, 0
        if noise and before_edge and rng.random() < 0.3:
            period = clocks * CLOCK_PS
            step_bit, step = rng.choice(before_edge), rng.choice([-1, 1]) * (clocks // 8 + 1) * CLOCK_PS
        lines.append(f"{period} {gap} {rng.choice([0, rng.randrange(period)])} {glitch} {step_bit} {step} {len(wire)} {''.join(map(str, wire))}")
    return lines


def check_rx(exe, clocks, vectors, want, rng, spread=0.005):
    """The right results for each bit string, at the right bits, and an ACK pulse only where it belongs."""
    log = simulate(exe, "rx", rx_lines(vectors, want, clocks, rng, spread))
    problems = [] if log[-1:] == ["END"] else ["rx: no end of simulation"]
    events, acks = collections.defaultdict(list), collections.defaultdict(list)
    for line in log:
        words = line.split()
        if words[0] == "V":
            events[words[1]].append(("ok", words[2], logged_frame(words[3:])))
        elif words[0] == "E":
            events[words[1]].append((CODES.get(words[3], "?"), words[2], None))
        elif words[0] == "A":
            acks[words[1]].append((words[2], words[3]))
    for k, ((kind, _), (results, _)) in enumerate(zip(vectors, want)):
        expected = [(verdict, str(at), expected_frame(frame) if frame else None) for verdict, at, frame, _ in results]
        if events[str(k)] != expected:
            problems.append(f"rx: vector {k} ({kind}): got {events[str(k)]}, wanted {expected}")
        expected = [(str(ack_at), str(clocks)) for *_, ack_at in results if ack_at is not None]
        if acks[str(k)] != expected:
            problems.append(f"rx: vector {k} ({kind}): ACK pulses {acks[str(k)]}, wanted {expected}")
    return problems


# ------------------------------------------------------ two nodes, one bus

def check_loop(exe, frames):
    log = simulate(exe, "loop", [tx_line(frame, -1) for frame in frames])
    want = []
    for k, frame in enumerate(frames):
        ident, ext, rtr, dlc, data = expected_frame(frame)
        sender, receiver = ("a", "b") if k % 2 == 0 else ("b", "a")
        want.append(f"R {receiver} {ident:08x} {ext} {rtr} {dlc:x} {data:016x}")
        want.append(f"T {sender} 1")
    want.append("END")
    if log == want:
        return []
    first = next((i for i, (a, b) in enumerate(zip(log, want)) if a != b), min(len(log), len(want)))
    return [f"loop: line {first}: got {log[first:first + 1]}, wanted {want[first:first + 1]}"]


# ------------------------------ a request while another node starts a frame

def received(node, frame):
    ident, ext, rtr, dlc, data = expected_frame(frame)
    return f"R {node} {ident:08x} {ext} {rtr} {dlc:x} {data:016x}"


def rivals(rng, count):
    """Frames for one arbitration. Their ids are close, so it often takes many bits to decide.

    Two different frames never have the same id, RTR and IDE: CAN does not allow that.
    """
    base, low = rng.randrange(1 << 11), rng.randrange(1 << 18)
    frames, heads = [], []
    while len(frames) < count:
        _, ext, rtr, dlc, data = random_frame(rng)
        top = rng.choice([base, base, base ^ 1 << rng.randrange(11), rng.randrange(1 << 11)])
        rest = rng.choice([low, low ^ 1 << rng.randrange(18), rng.randrange(1 << 18)])
        frame = (top << 18 | rest if ext else top, ext, rtr, dlc, data)
        head = canref.c_encode(frame, 0, arbitration_only=True)
        if head not in heads:
            frames.append(frame)
            heads.append(head)
    return frames


def check_race(exe, clocks, count, rng, stats):
    """Node a gets a request up to one bit before or after the testbench starts a frame.

    If the request is there when a reads the start bit, a takes part in the arbitration, and mkm-can's
    simulator says who wins. If it comes later, a must receive and acknowledge that frame first. In
    a third of the rounds the testbench starts in the third pause bit of an earlier frame, and the
    request is already there. If a has started itself before, the testbench does not send.
    """
    lines, cases = [], []
    for k in range(count):
        own, other = rivals(rng, 2)
        lead = random_frame(rng) if k % 3 == 0 else None
        wire = canref.c_encode(other, 0)
        when = rng.randrange(2 * clocks * CLOCK_PS) + (10 * clocks * CLOCK_PS if lead else 0)
        head = canref.c_encode(other, 0, arbitration_only=True)
        lines.append(f"{when} {rng.randrange(clocks * CLOCK_PS)} {tx_line(own, len(head))} {len(wire)} "
                     f"{''.join(map(str, wire))} " + (f"{len(canref.c_encode(lead, 1))} " + "".join(map(str, canref.c_encode(lead, 1))) if lead else "0 1"))
        # The node reads the start bit 1 to 2 clocks after it, plus the way to the sample point. The
        # request comes with the next falling clock edge and is in the buffer half a clock later.
        read = clocks + clocks * 3 // 4
        first, last = when / CLOCK_PS + 0.5, when / CLOCK_PS + 1.5
        joins = {True} if lead or last <= read + 1 else {False} if first > read + 2 else {True, False}
        cases.append((own, other, lead, joins))
    log = simulate(exe, "race", lines)
    problems = [] if log[-1:] == ["END"] else ["race: no end of simulation"]
    rounds, current = [], []
    for line in log:
        if line == "NEXT":
            rounds.append(sorted(current))
            current = []
        else:
            current.append(line)
    if len(rounds) != count:
        problems.append(f"race: {len(rounds)} rounds, wanted {count}")
    for k, (got, (own, other, lead, joins)) in enumerate(zip(rounds, cases)):
        first = [received("a", lead), received("b", lead)] if lead else []
        sent = [received("b", own), "T a 1"]
        whole = ["P", "K 1", received("a", other), received("b", other)]
        if "P" not in got:
            kind, want = "first", sent + ["C"]
            if lead:
                problems.append(f"race: round {k}: started before the pause was over")
        elif "L a" not in got and "K 1" in got:
            kind, want = "too late, received first", whole + sent
            if False not in joins:
                problems.append(f"race: round {k}: did not take part in the arbitration")
        else:
            bus = canref.Bus(3)
            bus.send(0, own)
            bus.send(2, other)
            winners, _ = bus.step()
            kind = ("won" if winners == [0] else "lost") + (", start bit in the third pause bit" if lead else "")
            want = sent + ["P"] if winners == [0] else ["L a"] + whole + sent
            if True not in joins:
                problems.append(f"race: round {k}: took part although the request came after the start bit")
        stats[kind] += 1
        if got != sorted(first + want):
            problems.append(f"race: round {k}: got {got}, wanted {sorted(first + want)}")
    return problems


# --------------------------------------------------------------------- main

def finish(problems):
    for problem in problems[:20]:
        print("DIFFERENT", problem[:400])
    if problems:
        sys.exit(f"compare: {len(problems)} differences")


def main():
    stats, problems = collections.Counter(), []
    for clocks, sent, good, damaged, lenient, exhaustive, overload, looped in (
            (16, 5000, 5000, 4000, 1500, 25, 1000, 1000),
            (12, 500, 500, 500, 200, 2, 100, 200),
            (25, 500, 500, 500, 200, 2, 100, 200)):
        rng = random.Random(f"can {clocks}")
        exe = compile_tb(clocks)
        print(f"{clocks} clocks per bit")

        frames = [random_frame(rng) for _ in range(sent)] + [random_frame(rng, 15) for _ in range(sent // 10)]
        over = sum(frame[3] > 8 for frame in frames)
        found = check_tx(exe, clocks, frames, rng)
        print(f"  send:      {len(frames) - over} frames against mkm-can's encoder, {over} with length code "
              f"9 to 15 against build(): {len(found)} differences")
        problems += found

        vectors = rx_vectors(rng, good, damaged, lenient, exhaustive, overload)
        here = collections.Counter()
        want, found = check_references(vectors, here)
        print(f"  reference: mkm-can and follow() on {here['compared with mkm-can']} bit strings without a note: "
              f"{len(found)} differences")
        problems += found
        found = check_rx(exe, clocks, vectors, want, rng)
        print(f"  receive:   {len(vectors)} bit strings: {len(found)} differences")
        problems += found
        stats.update(here)

        frames = [random_frame(rng, 15) for _ in range(looped)]
        found = check_loop(exe, frames)
        print(f"  two nodes: {looped} frames, clocks 0.4 % apart: {len(found)} differences", flush=True)
        problems += found

        races = collections.Counter()
        found = check_race(exe, clocks, looped // 2, rng, races)
        print(f"  request while another node starts: {looped // 2} rounds: {len(found)} differences", flush=True)
        for kind, number in sorted(races.items()):
            print(f"    {number:5} {kind}")
        problems += found
    print("\nReceive side, all three together:")
    for key in sorted(stats):
        print(f"  {stats[key]:6} {key}")
    finish(problems)
    print("compare: all the same")


def tolerance():
    """Good frames only, no delay, the sender off by a fixed amount. Prints a table.

    This is a difference between two bit rates. It is not an oscillator tolerance: that also needs
    room for delay and for error flags, and both ends share it. bus.py has the formula.
    """
    for clocks in (12, 16, 25):
        exe = compile_tb(clocks)
        rng = random.Random(f"tolerance {clocks}")
        vectors = rx_vectors(rng, 400, 0, 0, 0, 0)
        want, problems = check_references(vectors, collections.Counter())
        finish(problems)
        right = {}
        for step in range(-12, 13):              # quarters of a percent
            lines = []
            for line in rx_lines(vectors, want, clocks, rng, 0, noise=False):
                words = line.split()
                words[0] = str(round(clocks * CLOCK_PS * (1 + step / 400)))
                words[1] = "20"                  # a long pause, so one lost frame does not cost the next
                lines.append(" ".join(words))
            frames = {}
            for line in simulate(exe, "rx", lines):
                words = line.split()
                if words[0] == "V":
                    frames[words[1]] = logged_frame(words[3:])
            right[step] = sum(frames.get(str(k)) == expected_frame(w[0][0][2]) for k, w in enumerate(want))
        print(f"{clocks} clocks per bit, right frames out of {len(vectors)}, sender's bit time off by:")
        print("  " + "  ".join(f"{step / 4:+.2f}%:{count}" for step, count in right.items()))
        low = high = 0
        while right.get(low - 1) == len(vectors):
            low -= 1
        while right.get(high + 1) == len(vectors):
            high += 1
        print(f"  two nodes may be apart from {low / 4:+.2f} % to {high / 4:+.2f} % here (not an oscillator tolerance)", flush=True)
        if right[0] != len(vectors) or low > -2 or high < 2:
            sys.exit("tolerance: less than 0.5 % each way")


if __name__ == "__main__":
    if sys.argv[1:] == ["tolerance"]:
        tolerance()
    else:
        main()
