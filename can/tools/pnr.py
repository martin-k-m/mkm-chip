#!/usr/bin/env python3
"""Place and route of can_node on an iCE40 UP5K, and the clock speed that nextpnr estimates, over several seeds.

  python3 tools/pnr.py [seeds]         needs the tools of fpga/requirements.txt

fpga/pnr_top.v puts registers around the node, so that all its paths are timed. This is a model of the chip, worst case for this part.
Nothing ran on an FPGA. The paths from the rx pin and to the tx pin are not part of the number.
"""
import concurrent.futures
import json
import os
import statistics
import subprocess
import sys

from synth import ROOT, SOURCES

OUT = os.path.join(ROOT, "build", "pnr")
MHZ = 12                                         # the clock of the board that the SoC is made for
VARIANTS = {"timing inputs free": 0, "500 kbit/s fixed": 1}


def yosys(script):
    """yowasp-yosys sees the folder it runs in, so all paths are relative to can/."""
    subprocess.run(["yowasp-yosys", "-q", "-p", script], cwd=ROOT, check=True)


def cells(file):
    with open(os.path.join(OUT, file)) as f:
        found = json.load(f)["design"]["num_cells_by_type"]
    return found["SB_LUT4"], sum(count for name, count in found.items() if name.startswith("SB_DFF"))


def synth(fixed):
    yosys(f"read_verilog {SOURCES} fpga/pnr_top.v; chparam -set FIXED {fixed} pnr_top; "
          f"synth_ice40 -device u -top pnr_top -json build/pnr/top{fixed}.json; check -assert; tee -q -o build/pnr/top{fixed}.stat stat -json")
    return cells(f"top{fixed}.stat")


def place(fixed, seed):
    report = os.path.join("build", "pnr", f"report{fixed}-{seed}.json")
    subprocess.run(["yowasp-nextpnr-ice40", "-q", "--up5k", "--package", "sg48", "--freq", str(MHZ), "--timing-allow-fail", "--seed", str(seed),
                    "--json", f"build/pnr/top{fixed}.json", "--report", report], cwd=ROOT, check=True)
    with open(os.path.join(ROOT, report)) as f:
        data = json.load(f)
    (clock, result), = data["fmax"].items()
    path = next(p["path"] for p in data["critical_paths"] if p["from"].split()[-1] == p["to"].split()[-1] == clock)
    return {"seed": seed, "fmax": result["achieved"], "cells": data["utilization"]["ICESTORM_LC"]["used"], "from": path[0]["from"]["cell"],
            "to": path[-1]["to"]["cell"], "steps": sum(step["type"] == "logic" for step in path)}


def main():
    seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    os.makedirs(OUT, exist_ok=True)
    print(subprocess.run(["yowasp-yosys", "-V"], capture_output=True, text=True, check=True).stdout.strip())
    yosys(f"read_verilog {SOURCES}; synth_ice40 -device u -top can_node; tee -q -o build/pnr/node.stat stat -json")
    print("the node alone: {} LUT4, {} flip-flops".format(*cells("node.stat")))
    worst = []
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        for name, fixed in VARIANTS.items():
            luts, flops = synth(fixed)
            runs = list(pool.map(lambda seed: place(fixed, seed), range(1, seeds + 1)))
            speed = [run["fmax"] for run in runs]
            slow = min(runs, key=lambda run: run["fmax"])
            worst.append(slow["fmax"])
            print(f"{name}: with the registers around it {luts} LUT4, {flops} flip-flops, {runs[0]['cells']} of 5280 logic cells\n"
                  f"  {seeds} seeds: slowest {min(speed):.2f} MHz, median {statistics.median(speed):.2f}, fastest {max(speed):.2f}\n"
                  f"  slowest path, seed {slow['seed']}: {slow['steps']} steps, from {slow['from']} to {slow['to']}")
            with open(os.path.join(OUT, f"runs{fixed}.json"), "w") as f:
                json.dump(runs, f, indent=1)
    if min(worst) < MHZ:
        sys.exit(f"pnr: below {MHZ} MHz")
    print(f"pnr: every seed is above {MHZ} MHz")


if __name__ == "__main__":
    main()
