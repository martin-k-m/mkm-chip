"""scripts/flow.tcl must stop at the right step and say so. Needs iverilog, yosys and cc."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# One planted fault per step: (step, file, correct text, broken text). The first is in the
# map, the others are bugs in the generator, put into a copy of it.
FAULTS = [
    ("1 (generate)", "maps/timer.toml", 'bits = "3:1"', 'bits = "3:0"'),
    # An unknown name in the module: iverilog refuses it.
    ("2 (lint)", "regforge/rtl.py", '"endmodule", ""]', '"  assign nowhere.x = 1;", "endmodule", ""]'),
    # Two macros with one name: only the C compiler sees that.
    ("2 (lint)", "regforge/header.py", "{field}_SHIFT", "{reg}_SHIFT"),
    # Correct Verilog, wrong behaviour: only the simulation sees that.
    ("3 (simulate)", "regforge/rtl.py", "bus_valid && bus_write;", "bus_valid;"),
    # A latch that somebody asked for. Lint and simulation accept it, the synthesis check does not.
    ("4 (synthesise)", "regforge/rtl.py", '"endmodule", ""]',
     'off, "  logic kept;", "  always_latch if (bus_wr) kept = bus_valid;", on, "endmodule", ""]'),
]


class Flow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.copy = Path(folder.name) / "regforge"
        shutil.copytree(ROOT, self.copy, ignore=shutil.ignore_patterns("build", "__pycache__"))

    def make(self, *settings):
        env = {k: v for k, v in os.environ.items()
               if k not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAP", "BUS", "OUT", "STRICT", "VERILATOR")}
        result = subprocess.run(["make", "flow", *settings], cwd=self.copy, env=env,
                                capture_output=True, text=True)
        return result.returncode, result.stdout + result.stderr

    def test_stops_at_the_step_that_is_broken(self):
        for step, name, good, bad in FAULTS:
            with self.subTest(step=step, file=name, bad=bad):
                path = self.copy / name
                text = path.read_text()
                self.assertEqual(text.count(good), 1)
                path.write_text(text.replace(good, bad))
                code, output = self.make()
                path.write_text(text)
                self.assertNotEqual(code, 0, output)
                self.assertIn(f"flow: STOPPED at step {step}", output)
                self.assertNotIn(f"== step {int(step[0]) + 1} ", output)

    def test_good_map_passes_on_both_buses(self):
        for bus in ("simple", "apb"):
            code, output = self.make(f"BUS={bus}")
            self.assertEqual(code, 0, output)
            self.assertIn("PASS: ", output)
            self.assertIn("cells", output)
            self.assertNotIn("STOPPED", output)

    def test_missing_verilator_is_said_out_loud(self):
        code, output = self.make("VERILATOR=not-installed")
        self.assertEqual(code, 0, output)
        self.assertIn("flow: NOT COMPLETE, skipped: verilator", output)
        code, output = self.make("VERILATOR=not-installed", "STRICT=1")
        self.assertNotEqual(code, 0)
        self.assertIn("flow: STOPPED at step 2 (lint)", output)


if __name__ == "__main__":
    unittest.main()
