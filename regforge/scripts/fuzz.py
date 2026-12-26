#!/usr/bin/env python3
"""Make random register maps, generate each for both buses, lint and simulate.

Half of the maps get awkward names, to look for names that clash in the output."""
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


# Pieces of names that the generated code uses itself, and a few keywords.
WORDS = ("a", "b", "o", "i", "set", "ev", "hit", "clr", "exp", "bus", "wr", "wmask", "clk",
         "input", "wire", "reset", "shift", "mask", "offset")


def awkward_names(data, rng):
    """Rename everything from a few words, so that clashes are likely."""
    words = rng.sample(WORDS, 3) + ["o"]

    def name():
        return "_".join(rng.choice(words) for _ in range(rng.randint(1, 3)))
    data["block"]["name"] = name()
    for register in data["register"]:
        register["name"] = name()
        for field in register["field"]:
            field["name"] = name()
    return data


def maps(count):
    """count maps that regmap accepts. Awkward names are often refused: then try the next seed."""
    for seed in range(count):
        yield f"seed {seed}", regmap.parse(random_map(random.Random(seed)))
    seed = found = 0
    while found < count:
        rng = random.Random(seed)
        try:
            yield f"awkward names, seed {seed}", regmap.parse(awkward_names(random_map(rng), rng))
            found += 1
        except regmap.MapError:
            pass
        seed += 1


def run(command, folder):
    result = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    return result.returncode, (result.stdout + result.stderr).strip()


def main(count=25):
    lint = shutil.which("verilator")
    for bus in ("simple", "apb"):
        for name, block in maps(count):
            with tempfile.TemporaryDirectory() as folder:
                cli.write(cli.outputs(block, steps=50, bus=bus), folder)
                code, text = run(["iverilog", "-g2012", "-Wall", "-o", "sim.vvp", "-f", "sim.f"], folder)
                if code == 0 and not text:
                    code, text = run(["cc", "-std=c11", "-Wall", "-Werror", "-fsyntax-only", "-x", "c",
                                      f"include/{block.name}_regs.h"], folder)
                if code == 0 and not text and lint:
                    code, text = run([lint, "--lint-only", "-Wall", "-f", "rtl.f"], folder)
                    text = "" if code == 0 else text
                if code == 0 and not text:
                    code, text = run(["vvp", "sim.vvp"], folder)
                    if code == 0 and "PASS" in text:
                        continue
                print(f"{bus} bus, map with {name} failed:\n{text}")
                return 1
        print(f"{count} random maps and {count} with awkward names passed lint and simulation "
              f"on the {bus} bus (verilator: {'yes' if lint else 'NOT INSTALLED, skipped'})")
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 25))
