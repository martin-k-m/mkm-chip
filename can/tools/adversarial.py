#!/usr/bin/env python3
"""Attack the node with a bus that is driven clock by clock (tb/tb_adv.v).

  python3 tools/adversarial.py            all attacks
  python3 tools/adversarial.py mutants    plant bugs; every one must be noticed

Where the bits on the bus are whole bit times, canref.follow_all() says what a receiver
must report. Needs iverilog, gcc and deps/mkm-can (make deps). Exits with 1 on any failure.
"""
import collections
import os
import random
import shutil
import subprocess
import sys

import canref
import compare
from canref import BUILD, ROOT

CLOCK = 10_000                                    # ps


# ------------------------------------------------------------------ one case

class Case:
    """Commands for the testbench. Every case starts with a reset and 12 idle bits."""

    def __init__(self, n, label, clocks):
        self.label, self.n, self.clocks = label, n, clocks
        self.bit = clocks * CLOCK
        self.ops = ["R 1", f"L {4 * CLOCK} 1", "F", "R 0"]
        self.time = 4 * CLOCK
        self.idle(12)
        self.checks = []

    def hold(self, level, ps):
        if ps > 0:
            self.ops.append(f"L {ps} {level}")
            self.time += ps

    def idle(self, bits):
        self.hold(1, round(bits * self.bit))

    def send(self, wire, period=None, glitches=()):
        """Wire bits. glitches: (bit, first clock, clocks) where the level is inverted."""
        period = period or self.bit
        bad = collections.defaultdict(set)
        for bit, first, width in glitches:
            bad[bit].update(range(first, first + width))
        for i, level in enumerate(wire):
            if i not in bad:
                self.hold(level, period)
                continue
            for clock in range(self.clocks):
                self.hold(level ^ (clock in bad[i]), CLOCK)

    def request(self, frame):
        ident, ext, rtr, dlc, data = frame
        self.ops.append(f"Q {ident:x} {ext} {rtr} {dlc:x} {compare.data_word(data):x}")

    def reset(self, clocks=3):
        self.ops.append("R 1")
        self.hold(1, clocks * CLOCK)
        self.ops += ["F", "R 0"]


def good(frame):
    return ("ok", compare.expected_frame(frame))


def results(bits):
    """What follow() wants for a bus that carries these whole bits."""
    return [(verdict, compare.expected_frame(frame) if frame else None)
            for verdict, _, frame, _, _ in canref.follow_all(bits)[0]]


class Log:
    def __init__(self):
        self.rx, self.accepted, self.done, self.edges = [], [], [], []

    def sent(self, clocks, k, length):
        """The k-th frame on the tx pin: (start time, `length` bits). The node's own ACK pulses
        are on the same pin, so the testbench logs which edges are start bits."""
        start = next((t for t, level in self.edges if not level and t >= self.accepted[k]), None)
        if start is None:
            return None, []
        bits, level, j = [], 1, 0
        for i in range(length):
            at = start + i * clocks * CLOCK + clocks * CLOCK // 2
            while j < len(self.edges) and self.edges[j][0] <= at:
                level = self.edges[j][1]
                j += 1
            bits.append(level)
        return start, bits


def parse(lines, count):
    """One Log per case, with times counted from the case's marker."""
    logs, log, base = [Log() for _ in range(count)], None, 0
    for line in lines:
        words = line.split()
        if words[0] == "M":
            log, base = logs[int(words[1])], int(words[2])
        elif log is None:
            pass                              # reset, before the first case
        elif words[0] == "V":
            log.rx.append(("ok", compare.logged_frame(words[2:])))
        elif words[0] == "E":
            log.rx.append((compare.CODES.get(words[2], "?"), None))
        elif words[0] == "A":
            log.accepted.append(int(words[1]) - base)
        elif words[0] == "T":
            log.done.append((int(words[1]) - base, words[2]))
        elif words[0] == "K":
            log.edges.append((int(words[1]) - base, int(words[2] == "1")))   # x counts as dominant
    return logs


def compile_tb(clocks, rtl_dir=ROOT, name="adv"):
    os.makedirs(BUILD, exist_ok=True)
    exe = os.path.join(BUILD, f"{name}_{clocks}")
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", f"-Ptb_adv.N={clocks}", "-s", "tb_adv", "-o", exe]
                   + [os.path.join(rtl_dir, path) for path in compare.RTL] + [os.path.join(ROOT, "tb", "tb_adv.v")],
                   check=True)
    return exe


def run_cases(exe, cases, quiet=True):
    """Simulate all cases in one go and return the failures as (label, text).

    Quiet nodes send no error flags. The attacks that contain errors or a sender without an ACK need that:
    canref.follow_all() knows no flags. errors.py is the test for them.
    """
    with open(exe + ".in", "w") as f:
        for i, case in enumerate(cases):
            f.write("\n".join(["R 1", f"M {i}"] + case.ops) + "\n")
    try:
        subprocess.run(["vvp", "-n", exe, f"+IN={exe}.in", f"+OUT={exe}.out", *(["+QUIET"] if quiet else [])],
                       check=True, timeout=1500, stdout=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return [("simulation", "timeout")]
    with open(exe + ".out") as f:
        lines = f.read().splitlines()
    if lines[-1:] != ["END"]:
        return [("simulation", "no end")]
    failures = []
    for case, log in zip(cases, parse(lines, len(cases))):
        for check in case.checks:
            text = check(log)
            if text:
                failures.append((case.label, text))
                break
    return failures


def expect_rx(want):
    return lambda log: None if log.rx == want else f"received {log.rx}, wanted {want}"


def expect_sent(case, frames, spacing=False):
    """These frames on the tx pin, bit for bit, each reported done and not acknowledged."""
    def check(log):
        if len(log.accepted) != len(frames) or len(log.done) != len(frames):
            return f"{len(log.accepted)} frames started and {len(log.done)} done, wanted {len(frames)}"
        before = None
        for k, frame in enumerate(frames):
            wire = canref.build(frame, 0)
            start, bits = log.sent(case.clocks, k, len(wire))
            if bits != wire:
                return f"frame {k}: wrong bits on tx"
            if log.done[k][1] != "0":
                return f"frame {k}: ACK reported although nobody answered"
            if spacing and k and start - before != (len(canref.build(frames[k - 1], 0)) + 3) * case.bit:
                return f"frame {k}: starts {(start - before) / case.bit} bits after the one before"
            before = start
        return None
    return check


# ------------------------------------------------------------------- attacks

# A short standard frame and one with long runs of 0, so dominant bits follow each other.
PLAIN = (0x2A5, 0, 0, 1, (0x3C,))
ZEROS = (0x000, 0, 0, 2, (0x00, 0x00))
ONES = (0x7F0, 0, 0, 1, (0xFF,))


def attack_glitch_start(new, clocks, rng, scale):
    """A spike of up to SJW clocks (1 clock at least) inside the start bit of a frame."""
    sample = clocks * 3 // 4
    for frame in (PLAIN, ONES):
        for width in range(1, max(1, clocks // 8) + 1):
            for first in range(1, sample - width):
                case = new(f"start bit, {width} clock spike at clock {first}")
                case.send(canref.c_encode(frame, 0), glitches=[(0, first, width)])
                case.idle(12)
                case.checks.append(expect_rx([good(frame)]))


def attack_glitch_one(new, clocks, rng, scale):
    """One spike anywhere in the frame that does not cover a sample point."""
    sample, sjw = clocks * 3 // 4, max(1, clocks // 8)
    free = [c for c in range(clocks) if not sample - sjw - 1 <= c <= sample + sjw]
    for frame in (PLAIN, ZEROS):
        wire = canref.c_encode(frame, 0)
        for bit in range(len(wire) - 1):
            for first in rng.sample(free, min(scale, len(free))):
                case = new(f"one spike, bit {bit} clock {first} of {frame}")
                case.send(wire, glitches=[(bit, first, 1)])
                case.idle(12)
                case.checks.append(expect_rx([good(frame)]))


def attack_glitch_many(new, clocks, rng, scale):
    """Three spikes before the sample point of one bit: only one of them may move the clock."""
    for frame in (PLAIN, ONES):
        wire = canref.c_encode(frame, 0)
        for bit in range(1, len(wire) - 10):
            case = new(f"three spikes in bit {bit} of {frame}")
            spikes = [(bit, clocks * k // 8, 1) for k in (1, 2, 3)]
            case.send(wire, glitches=spikes)
            case.idle(12)
            case.checks.append(expect_rx([good(frame)]))


def attack_glitch_run(new, clocks, rng, scale):
    """One spike in every dominant bit that follows a dominant bit."""
    for frame in (ZEROS, (0, 1, 0, 8, (0,) * 8)):
        wire = canref.c_encode(frame, 0)
        spikes = [(i, clocks // 4, 1) for i in range(1, len(wire)) if wire[i] == 0 and wire[i - 1] == 0]
        case = new(f"a spike in every bit of the dominant runs of {frame}")
        case.send(wire, glitches=spikes)
        case.idle(12)
        case.checks.append(expect_rx([good(frame)]))


def attack_spike_on_idle(new, clocks, rng, scale):
    """A 1 clock spike on the idle bus, then a frame that starts 2 to 40 clocks later, also from a
    sender at the limits of its clock."""
    low, high = {12: (-1.00, 1.75), 16: (-1.50, 2.25), 25: (-1.50, 2.25)}[clocks]
    for frame in (PLAIN, ONES, ZEROS):
        for percent in (low, 0, high):
            for delay in range(2, 41):
                case = new(f"spike on idle, start bit {delay} clocks later, clock off by {percent} %")
                case.hold(0, CLOCK)
                case.hold(1, (delay - 1) * CLOCK)
                case.send(canref.c_encode(frame, 0), period=round(clocks * CLOCK * (1 + percent / 100)))
                case.idle(12)
                case.checks.append(expect_rx([good(frame)]))


def attack_phase(new, clocks, rng, scale):
    """A start bit at every half clock: on an idle bus, in the third pause bit, and after an error."""
    frame = ONES
    wire = canref.c_encode(frame, 0)
    broken = [0] * 8                              # a stuff error
    for half in range(2 * clocks):
        shift = half * CLOCK // 2 + 1000          # never on a clock edge
        for name, before, gap, want in (
                ("idle", [], 0, []),
                ("third pause bit", wire, 2, [good(frame)]),
                ("after an error", broken, 10, [("stuff", None)])):
            case = new(f"start of frame, {name}, {half} half clocks")
            case.hold(1, shift)
            case.send(before)
            case.idle(gap)
            case.hold(1, shift if name != "idle" else 0)
            case.send(wire)
            case.idle(12)
            case.checks.append(expect_rx(want + [good(frame)]))


def attack_drift(new, clocks, rng, scale):
    """Frames with 3 pause bits from a sender at the limits that README states."""
    low, high = {12: (-1.00, 1.75), 16: (-1.50, 2.25), 25: (-1.50, 2.25)}[clocks]
    for percent in (low, high):
        period = round(clocks * CLOCK * (1 + percent / 100))
        for k in range(20 * scale):
            case = new(f"clock off by {percent} %, run {k}")
            frames = [compare.random_frame(rng) for _ in range(4)]
            case.hold(1, rng.randrange(period))
            for frame in frames:
                case.send(canref.c_encode(frame, 0), period=period)
                case.hold(1, 3 * period + rng.randrange(-CLOCK, CLOCK))
            case.idle(12)
            case.checks.append(expect_rx([good(f) for f in frames]))


def attack_truncated(new, clocks, rng, scale):
    """A frame that stops after any bit, then a good one."""
    for frame in [PLAIN, ZEROS] + [compare.random_frame(rng) for _ in range(scale)]:
        wire = canref.c_encode(frame, 1)
        after = compare.random_frame(rng)
        for cut in range(1, len(wire)):
            bits = wire[:cut] + [1] * rng.choice([11, 20, 25]) + canref.c_encode(after, 0)
            case = new(f"{frame} cut after {cut} bits")
            case.send(bits)
            case.idle(20)
            want = results(bits)
            case.checks.append(expect_rx(want))


def attack_stuck(new, clocks, rng, scale):
    """The line held dominant, from idle and from inside a frame."""
    wire = canref.c_encode(PLAIN, 0)
    for length in list(range(1, 40)) + [200, 2000]:
        for start in (0, rng.randrange(1, len(wire) - 12)):
            for pause in (10, 11, 12):
                bits = wire[:start] + [0] * length + [1] * pause + wire
                case = new(f"stuck dominant for {length} bits after {start}, then {pause} recessive")
                case.send(bits)
                case.idle(20)
                case.checks.append(expect_rx(results(bits)))
    # released at any clock, not on a bit boundary
    for half in range(2 * clocks):
        case = new(f"stuck dominant, released {half} half clocks into a bit")
        case.hold(0, 30 * case.bit + half * CLOCK // 2 + 1000)
        case.idle(11)
        case.send(wire)
        case.idle(12)
        case.checks.append(expect_rx([("stuff", None), good(PLAIN)]))


def attack_garbage(new, clocks, rng, scale):
    """Random levels for random times, then a pause, a good frame, and a request."""
    for k in range(150 * scale):
        case = new(f"garbage {k}")
        longest = rng.choice([3, clocks // 2, 2 * clocks, 8 * clocks])
        level = 0
        for _ in range(rng.randrange(1, 200)):
            case.hold(level, rng.randrange(1000, longest * CLOCK))
            level ^= 1
        frame, own = compare.random_frame(rng), compare.random_frame(rng)
        case.idle(rng.choice([25, 30, 40]))
        case.send(canref.c_encode(frame, 0))
        case.idle(3)
        case.request(own)
        case.idle(180)

        def check(log, case=case, frame=frame, own=own):
            frames = [r for r in log.rx if r[0] == "ok"]
            if frames != [good(frame)] or log.rx[-1:] != [good(frame)]:
                return f"received {log.rx[-4:]}, wanted the last and only frame to be {good(frame)}"
            return expect_sent(case, [own])(log)
        case.checks.append(check)


def attack_reset_rx(new, clocks, rng, scale):
    """Reset at every bit of a received frame, then a good frame and a request."""
    wire = canref.c_encode(PLAIN, 0)
    for bit in range(len(wire)):
        case = new(f"reset in bit {bit} of a received frame")
        case.send(wire[:bit])
        case.hold(wire[bit], rng.randrange(1, clocks) * CLOCK)
        case.ops.append("R 1")
        case.hold(wire[bit], 3 * CLOCK)
        case.ops.append("R 0")
        case.send(wire[bit + 1:])
        case.idle(12)
        case.send(canref.c_encode(ONES, 0))
        case.idle(3)
        case.request(ZEROS)
        case.idle(90)
        # A frame is reported at the last but one bit. A reset after that changes nothing, and
        # a reset inside that bit can be before or after the report.
        allowed = [[good(ONES)]] if bit < len(wire) - 2 else [[good(PLAIN), good(ONES)]]
        if bit == len(wire) - 2:
            allowed.append([good(ONES)])

        def check(log, allowed=allowed, case=case):
            if log.rx not in allowed:                # no error either: the node waits for a pause
                return f"received {log.rx}, wanted {allowed[0]}"
            return expect_sent(case, [ZEROS])(log)
        case.checks.append(check)


def attack_reset_request(new, clocks, rng, scale):
    """Reset at every bit of a received frame, with a request right after it: wait for the end of the frame."""
    wire = canref.c_encode(PLAIN, 1)
    for bit in range(1, len(wire) - 11):
        case = new(f"reset and request in bit {bit} of a received frame")
        case.send(wire[:bit])
        case.ops.append("R 1")
        case.hold(wire[bit], 3 * CLOCK)
        case.ops += ["F", "R 0"]
        case.request(ZEROS)
        case.hold(wire[bit], case.bit - 3 * CLOCK)
        case.send(wire[bit + 1:])
        end = case.time
        case.idle(90)

        def check(log, end=end, case=case):
            if any(t < end for t, level in log.edges if level == 0):
                return "own bits on the bus before the other frame was over"
            return expect_sent(case, [ZEROS])(log)
        case.checks.append(check)


def attack_reset_tx(new, clocks, rng, scale):
    """Reset at every bit of a frame that the node sends."""
    wire = canref.build(PLAIN, 0)
    for bit in range(len(wire)):
        case = new(f"reset in bit {bit} of a sent frame")
        case.request(PLAIN)
        case.hold(1, round((bit + 0.6) * case.bit))
        case.reset()
        cut = case.time
        case.idle(14)
        case.send(canref.c_encode(ONES, 0))
        case.idle(3)
        case.request(ZEROS)
        case.idle(90)

        def check(log, cut=cut, case=case):
            early = [level for t, level in log.edges if t <= cut]
            if early and early[-1] != 1:
                return "tx still dominant after reset"
            if len(log.done) != 1 or log.done[0][0] < cut:
                return f"tx_done {log.done}, wanted one, for the frame after the reset"
            if [r for r in log.rx if r[0] == "ok"] != [good(ONES)]:
                return f"received {log.rx}"
            rest = Log()
            rest.edges, rest.done = log.edges, log.done
            rest.accepted = [t for t in log.accepted if t > cut]
            return expect_sent(case, [ZEROS])(rest)
        case.checks.append(check)


def attack_back_to_back(new, clocks, rng, scale):
    """Requests that are always waiting. Exactly 3 bits between the frames."""
    for k in range(scale):
        case = new(f"back to back {k}")
        frames = [compare.random_frame(rng, 15) for _ in range(40)]
        for frame in frames:
            case.request(frame)
        case.idle(40 * 170)
        case.checks += [expect_sent(case, frames, spacing=True), expect_rx([])]


def attack_request_during_rx(new, clocks, rng, scale):
    """A request at any moment of another node's frame: that frame first, then ours after 3 bits."""
    for k in range(60 * scale):
        other, own = compare.random_frame(rng), compare.random_frame(rng)
        wire = canref.c_encode(other, 0)
        case = new(f"request during reception {k}")
        at = rng.randrange(2 * case.bit, (len(wire) + 2) * case.bit)
        start = case.time
        case.send(wire[:at // case.bit])
        case.hold(wire[at // case.bit] if at // case.bit < len(wire) else 1, at % case.bit)
        case.request(own)
        left = wire[at // case.bit:]
        if left:
            case.hold(left[0], case.bit - at % case.bit)
            case.send(left[1:])
        case.idle(190)

        def check(log, start=start, length=len(wire), at=at, case=case, other=other, own=own):
            if log.rx != [good(other)]:
                return f"received {log.rx}"
            begin = log.sent(case.clocks, 0, 1)[0] if log.accepted else None
            earliest = start + (length + 3) * case.bit
            latest = max(earliest, start + at) + 2 * case.bit
            if begin is not None and not earliest <= begin <= latest:
                return f"own frame starts {(begin - earliest) / case.bit} bits after the pause"
            return expect_sent(case, [own])(log)
        case.checks.append(check)


ATTACKS = [attack_glitch_start, attack_glitch_one, attack_glitch_many, attack_glitch_run, attack_spike_on_idle,
           attack_phase, attack_drift, attack_truncated, attack_stuck, attack_garbage, attack_reset_rx, attack_reset_request,
           attack_reset_tx, attack_back_to_back, attack_request_during_rx]

# Good frames only, so these run on the node as it is.
NO_ERRORS = {attack_glitch_start, attack_glitch_one, attack_glitch_many, attack_glitch_run, attack_spike_on_idle, attack_drift}


def suite(exe, clocks, scale, quiet=False):
    """{attack name: (cases, failures)}"""
    out = {}
    for attack in ATTACKS:
        cases = []

        def new(label):
            cases.append(Case(len(cases), label, clocks))
            return cases[-1]

        attack(new, clocks, random.Random(f"{attack.__name__} {clocks}"), scale)
        failures = run_cases(exe, cases, quiet=attack not in NO_ERRORS)
        out[attack.__name__[7:]] = (len(cases), failures)
        if not quiet:
            print(f"  {attack.__name__[7:]:18} {len(cases):5} cases, {len(failures):4} failed", flush=True)
            for label, text in failures[:4]:
                print(f"      FAILED {label}: {text[:250]}")
    return out


def third_bit(exe, clocks):
    """The next frame starts in the third pause bit: how far off may that sender's clock be?"""
    steps, cases = range(-8, 9), []                # quarters of a percent
    for step in steps:
        rng = random.Random(f"third {clocks}")
        period = round(clocks * CLOCK * (1 + step / 400))
        for _ in range(100):
            case = Case(len(cases), step, clocks)
            frames = [compare.random_frame(rng) for _ in range(3)]
            case.hold(1, rng.randrange(period))
            for frame in frames:
                case.send(canref.c_encode(frame, 0), period=period)
                case.hold(1, 2 * period)
            case.idle(12)
            case.checks.append(expect_rx([good(f) for f in frames]))
            cases.append(case)
    bad = {label for label, _ in run_cases(exe, cases, quiet=False)}
    low = high = 0
    while low - 1 in steps and low - 1 not in bad:
        low -= 1
    while high + 1 in steps and high + 1 not in bad:
        high += 1
    print(f"  start in the third pause bit: all frames right from {low / 4:+.2f} % to {high / 4:+.2f} % (tried -2 to +2)")
    return 0 not in bad and low <= -2 and high >= 2


TIME, SER, BSP = "rtl/can_btl.v", "rtl/can_txser.v", "rtl/can_bsp.v"

# (name, file, text that is there exactly once, replacement)
MUTANTS = [
    ("timing: a second resync in one bit", TIME, "may   = last_sample & ~synced;", "may   = last_sample;"),
    ("timing: resync after a dominant sample", TIME, "may   = last_sample & ~synced;", "may   = ~synced;"),
    ("timing: a second hard sync inside the start bit", TIME, "hard_en & (held != hold);", "hard_en;"),
    ("timing: a 1 clock spike locks the hard sync", TIME, "(cfg_sjw == 2'd0) ? 3'd2 : jump[2:0];", "3'd1;"),
    ("sender: reset leaves the line as it is", BSP, "            tx          <= 1'b1;\n", ""),
    ("sender: reset does not stop the frame", BSP, "            is_tx       <= 1'b0;\n            tx_acked    <=", "            tx_acked    <="),
    ("sender: the run of the frame before stays", SER,
     "last  <= 1'b0;\n            run   <= 3'd1;", "last  <= 1'b0;"),
    ("sender: starts while another frame is on the bus", BSP, "(state == S_IDLE) & pending;", "pending;"),
    ("receiver: no wait for 11 recessive bits after reset", BSP,
     "state       <= S_WAIT;\n            count", "state       <= S_IDLE;\n            count"),
    ("receiver: a dominant bit does not restart the delimiter", BSP,
     "start again\n                            count <= 6'd7;", "start again\n                            count <= count;"),
]


def mutants():
    """Every planted bug must make at least one attack fail."""
    clean = suite(compile_tb(16), 16, 1, quiet=True)
    if any(failures for _, failures in clean.values()):
        sys.exit("adversarial mutants: the design itself fails")
    missed = []
    for name, path, old, new in MUTANTS:
        copy = os.path.join(BUILD, "adv_mutant")
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(os.path.join(ROOT, "rtl"), os.path.join(copy, "rtl"))
        with open(os.path.join(copy, path)) as f:
            text = f.read()
        if text.count(old) != 1:
            sys.exit(f"{name}: text found {text.count(old)} times")
        with open(os.path.join(copy, path), "w") as f:
            f.write(text.replace(old, new))
        out = suite(compile_tb(16, copy, "adv_mutant_tb"), 16, 1, quiet=True)
        seen = [f"{attack} {len(failures)}" for attack, (_, failures) in out.items() if failures]
        print(f"{name:56} {', '.join(seen) or 'MISSED'}", flush=True)
        if not seen:
            missed.append(name)
    print(f"adversarial mutants: {len(MUTANTS) - len(missed)} of {len(MUTANTS)} planted bugs caught")
    if missed:
        sys.exit(f"missed: {missed}")


def main():
    total = failed = 0
    for clocks, scale in ((16, 3), (12, 1), (25, 1)):
        print(f"{clocks} clocks per bit")
        exe = compile_tb(clocks)
        for count, failures in suite(exe, clocks, scale).values():
            total += count
            failed += len(failures)
        if not third_bit(exe, clocks):
            print("  FAILED: less than 0.5 % each way")
            failed += 1
    print(f"adversarial: {total} cases, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    mutants() if sys.argv[1:] == ["mutants"] else main()
