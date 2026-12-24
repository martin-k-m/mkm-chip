#!/usr/bin/env python3
"""The error counters (rtl/can_fce.v) alone, against the numbers of the CAN rules.

  python3 tools/fce.py          a directed test for each of rules 1 to 12, then random events
  python3 tools/fce.py mutants  plant bugs; every one must be noticed

The directed tests carry their numbers in the text below, worked out by hand from the Bosch text. The random
events are judged by faultref.py. The directed tests also run on faultref.py itself.
"""
import os
import random
import shutil
import subprocess
import sys

from faultref import GROUP, GROUPS, Counters, Event

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")

RX_ERR, TX_ERR = Event(0, "error"), Event(1, "error")
RX_FLAG, TX_FLAG = Event(0, "error", in_flag=1), Event(1, "error", in_flag=1)
NO_ACK, ARB_STUFF = Event(1, "error", no_ack=1), Event(1, "error", arb_stuff=1)
RX_OK, TX_OK = Event(0, "ok"), Event(1, "ok")
RX_FIRST, TX_FIRST = Event(0, "dom_first"), Event(1, "dom_first")
RX_EIGHT, TX_EIGHT = Event(0, "dom_eight"), Event(1, "dom_eight")
RX_DOM, TX_DOM = Event(0, "dom_passive"), Event(1, "dom_passive")
QUIET = Event(0)

ACTIVE, PASSIVE, OFF = "00", "10", "11"          # passive, bus_off

# (rule, what, steps). A step: event, how many times, then TEC, REC and state after it, and
# maybe the bit on the bus and the recover pin.
DIRECTED = [
    ("1", "a receiver's error counts 1", [(RX_ERR, 1, 0, 1, ACTIVE), (RX_ERR, 4, 0, 5, ACTIVE)]),
    ("1", "but not a bit error inside its own flag, that is rule 5", [(RX_FLAG, 1, 0, 8, ACTIVE)]),
    ("2", "dominant right after a receiver's error flag: 8 more, so 9 for the node that saw the error first",
     [(RX_ERR, 1, 0, 1, ACTIVE), (RX_FIRST, 1, 0, 9, ACTIVE)]),
    ("2", "not for a transmitter", [(TX_ERR, 1, 8, 0, ACTIVE), (TX_FIRST, 1, 8, 0, ACTIVE)]),
    ("3", "a transmitter's error counts 8", [(TX_ERR, 1, 8, 0, ACTIVE), (TX_ERR, 2, 24, 0, ACTIVE)]),
    ("3", "exception 1: no ACK counts while active, and no longer when passive",
     [(NO_ACK, 16, 128, 0, PASSIVE), (NO_ACK, 100, 128, 0, PASSIVE)]),
    ("3", "exception 1 does not hold if there is a dominant bit in the passive flag, and it counts once",
     [(NO_ACK, 16, 128, 0, PASSIVE), (NO_ACK, 1, 128, 0, PASSIVE), (TX_DOM, 1, 136, 0, PASSIVE), (TX_DOM, 5, 136, 0, PASSIVE)]),
    ("3", "a dominant bit in the passive flag after another error adds nothing",
     [(TX_ERR, 16, 128, 0, PASSIVE), (TX_ERR, 1, 136, 0, PASSIVE), (TX_DOM, 6, 136, 0, PASSIVE)]),
    ("3", "exception 1 needs a passive node, also when the receive counter made it passive",
     [(RX_ERR, 128, 0, 128, PASSIVE), (NO_ACK, 3, 0, 128, PASSIVE), (TX_DOM, 1, 8, 128, PASSIVE)]),
    ("3", "exception 2: a recessive stuff bit in the arbitration field read as dominant", [(ARB_STUFF, 5, 0, 0, ACTIVE)]),
    ("4", "a bit error inside a transmitter's own flag: 8", [(TX_ERR, 1, 8, 0, ACTIVE), (TX_FLAG, 1, 16, 0, ACTIVE)]),
    ("5", "a bit error inside a receiver's own flag: 8", [(RX_ERR, 1, 0, 1, ACTIVE), (RX_FLAG, 2, 0, 17, ACTIVE)]),
    ("6", "8 dominant bits after the flag, for a transmitter",
     [(TX_ERR, 1, 8, 0, ACTIVE), (TX_EIGHT, 1, 16, 0, ACTIVE), (TX_EIGHT, 3, 40, 0, ACTIVE)]),
    ("6", "8 dominant bits after the flag, for a receiver",
     [(RX_ERR, 1, 0, 1, ACTIVE), (RX_FIRST, 1, 0, 9, ACTIVE), (RX_EIGHT, 2, 0, 25, ACTIVE)]),
    ("7", "a frame sent: 1 less, and not below 0",
     [(TX_ERR, 1, 8, 0, ACTIVE), (TX_OK, 1, 7, 0, ACTIVE), (TX_OK, 7, 0, 0, ACTIVE), (TX_OK, 2, 0, 0, ACTIVE)]),
    ("8", "a frame received: 1 less, and not below 0",
     [(RX_ERR, 3, 0, 3, ACTIVE), (RX_OK, 2, 0, 1, ACTIVE), (RX_OK, 5, 0, 0, ACTIVE)]),
    ("8", "from above 127 to 127", [(RX_FLAG, 15, 0, 120, ACTIVE), (RX_ERR, 7, 0, 127, ACTIVE), (RX_FLAG, 1, 0, 135, PASSIVE),
                                    (RX_OK, 1, 0, 127, ACTIVE), (RX_OK, 1, 0, 126, ACTIVE)]),
    ("9", "passive at 128 by the transmit counter, not at 127",
     [(TX_ERR, 16, 128, 0, PASSIVE), (TX_OK, 1, 127, 0, ACTIVE), (TX_ERR, 1, 135, 0, PASSIVE)]),
    ("9", "passive at 128 by the receive counter, not at 127", [(RX_ERR, 127, 0, 127, ACTIVE), (RX_ERR, 1, 0, 128, PASSIVE)]),
    ("9", "the receive counter stops there and never means bus-off", [(RX_ERR, 128, 0, 128, PASSIVE), (RX_FLAG, 100, 0, 128, PASSIVE)]),
    ("10", "bus-off at 256, not at 255", [(TX_ERR, 16, 128, 0, PASSIVE), (TX_OK, 1, 127, 0, ACTIVE), (TX_ERR, 16, 255, 0, PASSIVE),
                                          (TX_ERR, 1, 263, 0, OFF)]),
    ("10", "a bus-off node counts nothing", [(TX_ERR, 32, 256, 0, OFF), (TX_ERR, 4, 256, 0, OFF), (TX_OK, 9, 256, 0, OFF), (RX_ERR, 9, 256, 0, OFF)]),
    ("11", "active again only when both counters are at 127 or less",
     [(RX_ERR, 128, 0, 128, PASSIVE), (TX_ERR, 16, 128, 128, PASSIVE), (TX_OK, 1, 127, 128, PASSIVE), (RX_OK, 1, 127, 127, ACTIVE)]),
    ("12", "back after 128 groups of 11 recessive bits, with both counters at 0",
     [(RX_ERR, 5, 0, 5, ACTIVE), (TX_ERR, 32, 256, 5, OFF), (QUIET, 1, 256, 5, OFF, 1, 1), (QUIET, 1407, 256, 5, OFF, 1), (QUIET, 1, 0, 0, ACTIVE, 1)]),
    ("12", "a dominant bit ends a group, but the groups before it still count",
     [(TX_ERR, 32, 256, 0, OFF), (QUIET, 1, 256, 0, OFF, 1, 1), (QUIET, 1100, 256, 0, OFF, 1), (QUIET, 10, 256, 0, OFF, 1), (QUIET, 1, 256, 0, OFF, 0),
      (QUIET, 307, 256, 0, OFF, 1), (QUIET, 1, 0, 0, ACTIVE, 1)]),
    ("12", "without the wish of the software it stays off", [(TX_ERR, 32, 256, 0, OFF), (QUIET, 3000, 256, 0, OFF, 1)]),
    ("12", "the wish counts only while the node is off", [(QUIET, 5, 0, 0, ACTIVE, 1, 1), (TX_ERR, 32, 256, 0, OFF), (QUIET, 2000, 256, 0, OFF, 1)]),
]


def pins(event, clear, bit, recover, count):
    flags = [clear, event.tx, event.what == "error", event.in_flag, event.no_ack, event.arb_stuff, event.what == "dom_passive",
             event.what == "dom_first", event.what == "dom_eight", event.what == "ok", bit, recover]
    return "".join(str(int(flag)) for flag in flags) + f" {count}"


def compile_tb(rtl_dir=ROOT, name="fce"):
    os.makedirs(BUILD, exist_ok=True)
    exe = os.path.join(BUILD, name)
    subprocess.run(["iverilog", "-g2012", "-Wall", "-Wno-timescale", "-s", "tb_fce", "-o", exe,
                    os.path.join(rtl_dir, "rtl", "can_fce.v"), os.path.join(ROOT, "tb", "tb_fce.v")], check=True)
    return exe


def simulate(exe, lines, *extra):
    with open(exe + ".in", "w") as f:
        f.write("\n".join(lines) + "\n")
    subprocess.run(["vvp", "-n", exe, f"+IN={exe}.in", f"+OUT={exe}.out", *extra], check=True, timeout=900, stdout=subprocess.DEVNULL)
    with open(exe + ".out") as f:
        out = f.read().splitlines()
    return out[:-1] if out[-1:] == ["END"] else []


def show(counters):
    return f"{counters.tec} {counters.rec} {int(counters.passive)} {int(counters.off)}"


def directed():
    """Input lines, wanted log lines, and a name for each line."""
    lines, want, names = [], [], []
    for rule, what, steps in DIRECTED:
        counters = Counters()
        for i, (event, count, tec, rec, state, *rest) in enumerate(steps):
            bit, recover = (rest + [1, 0])[:2] if len(rest) != 1 else (rest[0], 0)
            lines.append(pins(event, i == 0, bit, recover, count))
            want.append(f"{tec} {rec} {state[0]} {state[1]}")
            names.append(f"rule {rule}: {what}, step {i + 1}")
            for _ in range(count):
                counters.step(event, bit, recover)
            if show(counters) != want[-1]:
                sys.exit(f"fce: faultref.py says {show(counters)}, the directed test {want[-1]}: {names[-1]}")
    return lines, want, names


def random_events(rng, runs, length):
    """Runs from reset, each with its own mix, so that some climb to bus-off and others stay low."""
    lines, want, names, seen = [], [], [], {"passive": 0, "off": 0, "back": 0}
    for run in range(runs):
        counters = Counters()
        bad = rng.choice([0.05, 0.12, 0.2, 0.5])
        sender = rng.choice([0.1, 0.5, 0.9])
        for i in range(length):
            tx, bit, recover, count = int(rng.random() < sender), int(rng.random() < 0.9), int(rng.random() < 0.05), 1
            if counters.off:
                count, bit = rng.choice([(1, 1), (1, 0), (10, 1), (11, 1), (400, 1)])
            if rng.random() < bad:
                what = rng.choice(["error"] * 4 + ["dom_passive", "dom_first", "dom_eight"])
                cause = rng.choice(["", "", "in_flag", "no_ack", "arb_stuff"]) if what == "error" else ""
                if not tx and cause in ("no_ack", "arb_stuff"):
                    cause = ""                   # only a transmitter has these
                event = Event(tx, what, **({cause: 1} if cause else {}))
            else:
                event = Event(tx, rng.choice(["ok", None]))
            was_off, was_passive = counters.off, counters.passive
            for _ in range(count):
                counters.step(event, bit, recover)
            seen["passive"] += counters.passive and not was_passive
            seen["off"] += counters.off and not was_off
            seen["back"] += was_off and not counters.off
            lines.append(pins(event, i == 0, bit, recover, count))
            want.append(show(counters))
            names.append(f"random run {run}, step {i}: {event}")
    return lines, want, names, seen


def differences(exe, lines, want, names):
    got = simulate(exe, lines)
    if len(got) != len(want):
        return [f"{len(got)} results, wanted {len(want)}"]
    return [f"{name}: got {a}, wanted {b}" for a, b, name in zip(got, want, names) if a != b]


def pulse_differences(exe):
    """A request to come back that lasts one clock, at each place in a bit. It holds from the next sample on, and
    then come 128 times 11 bits. At place 0 that sample is the one in the same clock."""
    got = simulate(exe, [], "+PULSE")
    want = [f"{place} {GROUPS * GROUP + (place > 0)}" for place in range(16)]
    if len(got) != len(want):
        return [f"rule 12: {len(got)} pulses, wanted {len(want)}"]
    return [f"rule 12: request for one clock, place and bits until back: got {a}, wanted {b}" for a, b in zip(got, want) if a != b]


FCE = "rtl/can_fce.v"
# (name, text that is there exactly once, replacement)
MUTANTS = [
    ("rule 1: a receiver's error counts nothing", "rx_1 = ~is_tx & err & ~in_flag;", "rx_1 = 1'b0;"),
    ("rule 5: missing", "(err & in_flag) | dom_first", "dom_first"),
    ("rule 2: missing", "(err & in_flag) | dom_first | dom_eight", "(err & in_flag) | dom_eight"),
    ("rule 3: exception 1 missing", "~(no_ack & passive)", "1'b1"),
    ("rule 3: exception 1 also for an active node", "~(no_ack & passive)", "~no_ack"),
    ("rule 3: exception 1 also with a dominant bit in the flag", "(dom_passive & owed)", "1'b0"),
    ("rule 3: a dominant bit in the passive flag counts after every error", "(dom_passive & owed)", "dom_passive"),
    ("rule 3: a dominant bit in the passive flag counts every time", "else if (dom_passive)", "else if (1'b0)"),
    ("rule 3: exception 2 missing", " & ~arb_stuff", ""),
    ("rule 6: missing for a transmitter", "(dom_passive & owed) | dom_eight", "(dom_passive & owed)"),
    ("rule 6: missing for a receiver", "dom_first | dom_eight", "dom_first"),
    ("rule 7: goes below 0", "ok & is_tx & (tec != 9'd0)", "ok & is_tx"),
    ("rule 8: counts down from above 127", "rec[7] ? 8'd127 : rec - 8'd1", "rec - 8'd1"),
    ("rule 8: also for a transmitter", "ok & ~is_tx & (rec != 8'd0)", "ok & (rec != 8'd0)"),
    ("rule 9: the receive counter does not make passive", "| rec[7];", ";"),
    ("rule 10: bus-off at 128", "bus_off = tec[8]", "bus_off = tec[7]"),
    ("rule 11: active when one of the two is low", "tec[8] | tec[7] | rec[7]", "tec[8] | (tec[7] & rec[7])"),
    ("rule 12: one group too few", "groups == 7'd127", "groups == 7'd126"),
    ("rule 12: groups of 10", "run == 4'd10", "run == 4'd9"),
    ("rule 12: a dominant bit starts all groups again", "run <= 4'd0;                       // dominant", "begin run <= 4'd0; groups <= 7'd0; end"),
    ("rule 12: a dominant bit is ignored", "run <= 4'd0;                       // dominant", ";"),
    ("rule 12: comes back without being asked", "recovering <= recover | asked;", "recovering <= 1'b1;"),
    ("rule 12: a request between two samples is lost", "recovering <= recover | asked;", "recovering <= recover;"),
    ("rule 12: the receive counter stays", "rec        <= 8'd0;                // back", ""),
    ("the receive counter runs over", "(rx_1 | rx_8) & ~rec[7]", "(rx_1 | rx_8)"),
]


def work(runs):
    directed_ = directed()
    lines, want, names, seen = random_events(random.Random("fce"), runs, 400)
    return directed_, (lines, want, names), seen


def mutants():
    tests, rand, _ = work(60)
    exe = compile_tb()
    if differences(exe, *tests) or pulse_differences(exe) or differences(exe, *rand):
        sys.exit("fce mutants: the design itself fails")
    missed = 0
    for i, (name, old, new) in enumerate(MUTANTS):
        copy = os.path.join(BUILD, "fce_mutant")
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(os.path.join(ROOT, "rtl"), os.path.join(copy, "rtl"))
        with open(os.path.join(copy, FCE)) as f:
            text = f.read()
        if text.count(old) != 1:
            sys.exit(f"{name}: text found {text.count(old)} times")
        with open(os.path.join(copy, FCE), "w") as f:
            f.write(text.replace(old, new))
        exe = compile_tb(copy, f"fce_mutant{i}")
        first = differences(exe, *tests) + pulse_differences(exe)
        second = differences(exe, *rand)
        rules = sorted({text.split(":")[0] for text in first}, key=lambda r: int(r.split()[1]))
        print(f"{name:66} directed: {', '.join(rules) or '-':24} random: {'caught' if second else '-'}", flush=True)
        missed += not first
    print(f"fce mutants: {len(MUTANTS) - missed} of {len(MUTANTS)} planted bugs caught by the directed tests")
    if missed:
        sys.exit(1)


def main():
    tests, rand, seen = work(1000)
    exe = compile_tb()
    first = differences(exe, *tests)
    rules = {rule for rule, *_ in DIRECTED}
    print(f"directed: {len(DIRECTED)} tests for {len(rules)} rules, {len(tests[0])} steps: {len(first)} differences")
    pulses = pulse_differences(exe)
    print(f"request to come back for one clock, at each of 16 places in a bit: {len(pulses)} differences")
    first += pulses
    second = differences(exe, *rand)
    print(f"random: {len(rand[0])} steps in 1000 runs from reset: {len(second)} differences")
    print(f"  became passive {seen['passive']} times, bus-off {seen['off']} times, came back {seen['back']} times")
    for text in (first + second)[:20]:
        print("DIFFERENT", text)
    if first or second:
        sys.exit(1)
    print("fce: all the same")


if __name__ == "__main__":
    mutants() if sys.argv[1:] == ["mutants"] else main()
