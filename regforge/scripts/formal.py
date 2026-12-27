#!/usr/bin/env python3
"""Prove the generated APB block against properties made from the register map. Needs Yosys only.

  python3 scripts/formal.py                 prove, and find a real case for every property
  python3 scripts/formal.py --fuzz 10       the same for 10 random maps and 10 with awkward names
  python3 scripts/formal.py --bugs          plant bugs: each must break a proof
"""
import argparse
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from regforge import __main__ as cli, formal, regmap  # noqa: E402

JOBS = 3  # Yosys processes at a time
STEPS = 8  # clocks: the longest induction, and the length of the search for a real case

# What Yosys says at the end of a run, and what it means. Anything else is an error, never a pass.
VERDICTS = {
    "Induction step proven: SUCCESS!": "proved",
    "SAT temporal induction proof finished - model found for base case: FAIL!": "broken",
    "Reached maximum number of time steps -> proof failed.": "not proved",
    "SAT solving finished - model found:": "reached",
    "SAT solving finished - no model found.": "NEVER",
}


def script(block, ends):
    """Two questions for each property: does it always hold (ok), and does its case ever happen (case)?"""
    lines = ["read_verilog -sv design.sv", f"hierarchy -check -top {block.name}_apb_props",
             "proc", "flatten",
             "check -assert",  # no signal with two drivers or none: sat would accept both
             # The solver has one step per clock and no edges, so look at the clock of each flip-flop here.
             "opt_clean", "select -assert-none t:$*latch* t:$sr", "select -assert-none r:CLK_POLARITY=1'0",
             "select -assert-none t:$*ff* w:clk %co1:+[CLK] %d",
             # async2sync: one step per clock. An active reset still acts at once, without an edge.
             "async2sync"]
    for name, ok, _ in formal.properties(block):
        if ok and "ok" in ends:
            lines += [f"log @@ {name}_ok", f"sat -tempinduct -maxsteps {STEPS} -set-at 1 rst_n 0 -prove {name}_ok 1"]
        if "case" in ends:
            lines += [f"log @@ {name}_case", f"sat -seq {STEPS} -set legal 1 -set-at 1 rst_n 0 -set-at 1 psel 0 "
                                             f"-set-at {STEPS} {name}_case 1"]
    return "\n".join(lines) + "\n"


def verdicts(log, wanted):
    """{name: verdict} from the Yosys log. Exactly one verdict for each question, or it stops."""
    found = {}
    for part in re.split(r"^@@ ", log, flags=re.M)[1:]:
        name, _, text = part.partition("\n")
        said = [verdict for line, verdict in VERDICTS.items() if line in text]
        if len(said) != 1 or name in found:
            raise SystemExit(f"cannot read what Yosys said about {name}: {said}")
        found[name.strip()] = said[0]
    if list(found) != wanted:
        raise SystemExit(f"Yosys did not answer every question: {sorted(set(wanted) - set(found))}")
    return found


def solve(block, files, props=None, ends=("ok", "case")):
    """Run Yosys on these files, return {name: verdict}."""
    design = [files[f"rtl/{block.name}_{part}.sv"] for part in ("regs", "apb")]
    wanted = [f"{name}_{end}" for name, ok, _ in formal.properties(block)
              for end in ends if ok or end == "case"]
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "design.sv").write_text("\n".join([*design, props or formal.generate(block)]))
        (Path(folder) / "run.ys").write_text(script(block, ends))
        run = subprocess.run(["yosys", "-Q", "-T", "-s", "run.ys"], cwd=folder, capture_output=True, text=True)
    if run.returncode != 0:
        raise SystemExit(f"yosys failed:\n{run.stdout[-1500:]}{run.stderr}")
    return verdicts(run.stdout, wanted)


def split(found):
    """(properties not proved, cases never reached)"""
    return ([f"{n[:-3]} ({v})" for n, v in found.items() if n.endswith("_ok") and v != "proved"],
            [n[:-5] for n, v in found.items() if n.endswith("_case") and v != "reached"])


def prove(name, block, verbose=True):
    found = solve(block, cli.outputs(block, bus="apb"))
    bad, never = split(found)
    lines = []
    if verbose:
        for prop, ok, _ in formal.properties(block):
            lines.append(f"  {prop:<16} {found[prop + '_ok'] if ok else '-':<12} case {found[prop + '_case']}")
    proofs = sum(n.endswith("_ok") for n in found)
    lines.append(f"{name}: {proofs - len(bad)} of {proofs} properties proved, "
          f"{len(found) - proofs - len(never)} of {len(found) - proofs} cases reached")
    lines += [f"  NOT PROVED: {text}" for text in bad] + [f"  NEVER HAPPENS: {text}" for text in never]
    print("\n".join(lines), flush=True)
    return not bad and not never


FLOPS = "  always_ff @(posedge clk or negedge rst_n) begin"
COUNTER = ("  logic [12:0] count;  // stops at 5000\n  always_ff @(posedge clk or negedge rst_n)\n"
           "    if (!rst_n) count <= 0; else if (bus_wr && count != 5000) count <= count + 1;\n")
# Bugs that the generated testbench does not see: (name, expected verdict, [(correct text, broken text)]).
HIDDEN = [
    ("one data value is not stored", "broken",
     [("if (bus_wr && hit_load) begin", "if (bus_wr && hit_load && bus_wdata != 32'hdeadbeef) begin")]),
    ("an odd address also writes ctrl", "broken",
     [("hit_ctrl = (bus_addr == 8'h00);", "hit_ctrl = (bus_addr == 8'h00) || (bus_addr == 8'h9d);")]),
    ("ctrl is stuck after 5000 writes", "not proved",
     [(FLOPS, COUNTER + FLOPS), ("if (bus_wr && hit_ctrl)", "if (bus_wr && hit_ctrl && count != 5000)")]),
]


def replace(text, good, bad):
    assert text.count(good) == 1, f"text to break not found exactly once: {good}"
    return text.replace(good, bad)


def bugs():
    from mutants import planted, simulate
    missed, broken = [], set()
    for map_name in ("timer", "gpio"):
        block, files, planned = planted(map_name, "apb")
        expected = {}
        if map_name == "timer":
            for name, verdict, changes in HIDDEN:
                text = files["rtl/timer_regs.sv"]
                for good, bad in changes:
                    text = replace(text, good, bad)
                planned.append((name, "rtl/timer_regs.sv", text))
                expected[name] = verdict
        with ThreadPoolExecutor(JOBS) as pool:
            answers = list(pool.map(lambda bug: solve(block, {**files, bug[1]: bug[2]}, ends=("ok",)), planned))
        for (name, file, text), found in zip(planned, answers):
            bad, _ = split(found)
            broken |= {b.split(" (")[0].split("_")[0] for b in bad}
            ok = bool(bad) and (name not in expected or any(expected[name] in b for b in bad))
            missed += [] if ok else [f"{map_name}: {name}"]
            print(f"{'caught' if ok else 'MISSED'}  {map_name}: {name:<44} {', '.join(bad)}")
            if name in expected:
                with tempfile.TemporaryDirectory() as folder:
                    cli.write({**files, file: text}, folder)
                    run = simulate(folder)
                print(f"        the generated testbench says: {run.stdout.strip().splitlines()[0]}")
                if run.returncode != 0:
                    missed.append(f"{name}: the testbench does see it, so the text above is out of date")
        kinds = {n.split("_")[0] for n, ok, _ in formal.properties(block) if ok}
        if map_name == "timer" and kinds - broken:
            missed.append(f"no bug broke these properties: {sorted(kinds - broken)}")

        if map_name == "timer":  # the search for real cases must be able to fail too
            regs, props = files["rtl/timer_regs.sv"], formal.generate(block)
            dead = {**files, "rtl/timer_regs.sv": replace(regs, "| status_done_set_i;", "| 1'b0;")}
            _, never = split(solve(block, dead))
            print(f"{'caught' if never else 'MISSED'}  reachability: hardware event not connected: never {never}")
            empty = replace(props, "wire reading_load = access &&", "wire reading_load = access && !psel &&")
            bad, unread = split(solve(block, files, empty))
            fine = not bad and unread == ["read_load"]
            print(f"{'caught' if fine else 'MISSED'}  reachability: a property that checks nothing: "
                  f"not proved {bad}, never {unread}")
            missed += ([] if never else ["dead event"]) + ([] if fine else ["empty property"])
    for text in missed:
        print(f"MISSED: {text}")
    print("every planted bug was caught, every kind of property was broken by one" if not missed else "FAILED")
    return not missed


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("maps", nargs="*", default=[ROOT / "maps/timer.toml", ROOT / "maps/gpio.toml"])
    args.add_argument("--fuzz", type=int, default=0, metavar="N")
    args.add_argument("--bugs", action="store_true")
    opts = args.parse_args()
    if opts.bugs:
        return 0 if bugs() else 1
    if opts.fuzz:
        from fuzz import maps
        with ThreadPoolExecutor(JOBS) as pool:
            results = list(pool.map(lambda m: prove(*m, verbose=False), maps(opts.fuzz)))
    else:
        results = [prove(Path(path).stem, regmap.load(path)) for path in opts.maps]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
