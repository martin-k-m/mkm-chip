#!/usr/bin/env python3
"""Make random register maps, generate each for both buses, lint and simulate."""
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from regforge import __main__ as cli, regmap  # noqa: E402


def random_map(rng):
    registers, addr_width = [], rng.randint(3, 16)
    slots = range(0, min(64, 1 << addr_width), 4)
    for i, offset in enumerate(rng.sample(slots, rng.randint(1, min(5, len(slots))))):
        fields, low = [], rng.randint(0, 3)
        while low < 32 and len(fields) < 4:
            high = min(31, low + rng.choice([0, 0, 1, 3, 7, 15, 31]))
            access = rng.choice(regmap.ACCESS)
            field = {"name": f"f{len(fields)}", "bits": f"{high}:{low}", "access": access}
            if access != "ro":
                field["reset"] = rng.getrandbits(high - low + 1)
            fields.append(field)
            low = high + 1 + rng.randint(0, 8)
        registers.append({"name": f"r{i}", "offset": offset, "field": fields})
    return {"block": {"name": "fuzz", "addr_width": addr_width}, "register": registers}


def run(command, folder):
    result = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    return result.returncode, (result.stdout + result.stderr).strip()


def main(count=25):
    lint = shutil.which("verilator")
    for bus in ("simple", "apb"):
        for seed in range(count):
            block = regmap.parse(random_map(random.Random(seed)))
            with tempfile.TemporaryDirectory() as folder:
                cli.write(cli.outputs(block, seed=seed, steps=50, bus=bus), folder)
                code, text = run(["iverilog", "-g2012", "-Wall", "-o", "sim.vvp", "-f", "sim.f"], folder)
                if code == 0 and not text and lint:
                    code, text = run([lint, "--lint-only", "-Wall", "-f", "rtl.f"], folder)
                    text = "" if code == 0 else text
                if code == 0 and not text:
                    code, text = run(["vvp", "sim.vvp"], folder)
                    if code == 0 and "PASS" in text:
                        continue
                print(f"{bus} bus, map seed {seed} failed:\n{text}")
                return 1
        print(f"{count} random maps passed lint and simulation on the {bus} bus "
              f"(verilator: {'yes' if lint else 'no'})")
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 25))
