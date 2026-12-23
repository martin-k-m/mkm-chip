#!/usr/bin/env python3
"""Planted bugs for the async FIFO: does tb/tb_async_fifo.v notice them?

Each entry below changes the text of rtl/async_fifo.v in a scratch copy. The bug is
then simulated twice: with zero delay, and with random wire delay on the crossing
pointer buses (+SKEW). Each entry says what must happen in both modes, and the script
fails if anything else happens.

Two entries matter most:
  binary-pointers             passes with zero delay and fails with wire delay. This is
                              why the pointers cross as Gray code.
  one-flip-flop-synchronizer  passes both ways. It is a real bug on a chip, and this
                              simulation cannot see it: there is no metastability.

Usage: python3 tools/fifo_mutation_check.py     (needs iverilog)
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RTL = "rtl/async_fifo.v"
SEEDS = [1, 2, 3, 4, 5]
PASS, FAIL = "passes", "FAILS"

FULL = "{~rgray_s2[AW:AW-1], rgray_s2[AW-2:0]}"
EMPTY = "(rgray_next == wgray_s2)"

# (name, [(text to find exactly once, replacement)], expected zero delay, expected wire delay)
MUTANTS = [
    ("binary-pointers", [
        ("wgray_next = wbin_next ^ (wbin_next >> 1);", "wgray_next = wbin_next;"),
        ("rgray_next = rbin_next ^ (rbin_next >> 1);", "rgray_next = rbin_next;"),
        # the correct full test for binary pointers: only the top bit differs
        (FULL, "{~rgray_s2[AW], rgray_s2[AW-1:0]}"),
    ], PASS, FAIL),
    ("one-flip-flop-synchronizer", [
        (FULL, "{~rgray_s1[AW:AW-1], rgray_s1[AW-2:0]}"),
        (EMPTY, "(rgray_next == wgray_s1)"),
    ], PASS, PASS),
    ("full-inverts-only-the-top-bit", [(FULL, "{~rgray_s2[AW], rgray_s2[AW-1:0]}")], FAIL, FAIL),
    ("full-one-write-late", [("(wgray_next == {~", "(wgray == {~")], FAIL, FAIL),
    ("empty-one-read-late", [(EMPTY, "(rgray == wgray_s2)")], FAIL, FAIL),
    ("empty-ignores-the-top-bit", [(EMPTY, "(rgray_next[AW-1:0] == wgray_s2[AW-1:0])")], FAIL, FAIL),
]


def simulate(rtl_path, work):
    """Returns {"zero": (result, first FAIL text), "delay": (...)} over all seeds."""
    exe = os.path.join(work, "sim")
    build = subprocess.run(["iverilog", "-g2005-sv", "-o", exe, rtl_path,
                            os.path.join(ROOT, "tb", "tb_async_fifo.v")],
                           capture_output=True, text=True)
    if build.returncode != 0:
        sys.exit("fifo mutation check: does not compile\n" + build.stderr)
    results = {}
    for mode, extra in (("zero", []), ("delay", ["+SKEW"])):
        seen, why = set(), ""
        for seed in SEEDS:
            out = subprocess.run(["vvp", "-n", exe, f"+SEED={seed}"] + extra,
                                 capture_output=True, text=True, timeout=600).stdout
            if "ALL PASSED" in out:
                seen.add(PASS)
            elif "FAILED" in out:
                seen.add(FAIL)
                first = [line for line in out.splitlines() if line.startswith("FAIL (")]
                why = why or (first[0].split(": ", 1)[1] if first else "")
            else:
                seen.add("gave no verdict")
        result = seen.pop() if len(seen) == 1 else "differs between seeds"
        results[mode] = (result, why)
    return results


def main():
    with open(os.path.join(ROOT, RTL)) as f:
        original = f.read()
    unexpected = caught = missed = 0
    with tempfile.TemporaryDirectory(prefix="fifo-mut.") as work:
        entries = [("unchanged design", [], PASS, PASS)] + MUTANTS
        for name, edits, want_zero, want_delay in entries:
            text = original
            for find, replacement in edits:
                if text.count(find) != 1:
                    sys.exit(f"{name}: text to replace found {text.count(find)} times: {find}")
                text = text.replace(find, replacement)
            path = os.path.join(work, "async_fifo.v")
            with open(path, "w") as f:
                f.write(text)
            got = simulate(path, work)
            zero, delay = got["zero"][0], got["delay"][0]
            ok = (zero, delay) == (want_zero, want_delay)
            unexpected += not ok
            if edits:
                if FAIL in (zero, delay):
                    caught += 1
                else:
                    missed += 1
            why = got["delay"][1] or got["zero"][1]
            print(f"{name:31} zero delay: {zero:7} wire delay: {delay:7}"
                  f"{'' if ok else '  UNEXPECTED'}{'  (' + why + ')' if why else ''}")
    print(f"{len(MUTANTS)} planted bugs, seeds {SEEDS[0]} to {SEEDS[-1]}: {caught} caught, "
          f"{missed} not caught (one flip-flop synchronizer: expected), {unexpected} unexpected")
    sys.exit(1 if unexpected else 0)


if __name__ == "__main__":
    main()
