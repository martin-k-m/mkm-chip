"""The checks in scripts/formal.py and scripts/coverage.py must not pass by accident."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import coverage  # noqa: E402
import formal as prover  # noqa: E402
from regforge import __main__ as cli, formal, regmap  # noqa: E402

PROVED = "Induction step proven: SUCCESS!"


class ReadingYosys(unittest.TestCase):
    """No answer, a strange answer or a missing question must stop the run, never count as a pass."""

    def test_good_log(self):
        self.assertEqual(prover.verdicts(f"@@ a_ok\n{PROVED}\n", ["a_ok"]), {"a_ok": "proved"})

    def test_bad_logs(self):
        for log, wanted in ((f"@@ a_ok\nsomething else\n", ["a_ok"]), (f"@@ a_ok\n{PROVED}\n", ["a_ok", "b_ok"]),
                            (f"@@ a_ok\n{PROVED}\nSAT solving finished - model found:\n", ["a_ok"]), ("", ["a_ok"])):
            with self.subTest(log), self.assertRaises(SystemExit):
                prover.verdicts(log, wanted)


class ResetToOne(unittest.TestCase):
    """A w1c field that resets to 1. The testbench never cleared one before a reset until coverage said so."""

    def setUp(self):
        self.block = regmap.parse({"block": {"name": "x", "addr_width": 4}, "register": [
            {"name": "a", "offset": 0, "field": [{"name": "f", "bits": "0", "access": "w1c", "reset": 1}]}]})
        self.files = cli.outputs(self.block, bus="apb")
        good, flops = "a_f_o <= 1'h1;", "  always_ff @(posedge clk or negedge rst_n) begin"
        text = self.files["rtl/x_regs.sv"]
        self.assertEqual((text.count(good), text.count(flops)), (1, 1))
        # Broken: only the first reset, at power up, does anything.
        self.bad = {**self.files, "rtl/x_regs.sv": text.replace(good, "a_f_o <= woke ? a_f_o : 1'h1;").replace(
            flops, "  logic woke = 0;\n  always_ff @(posedge clk) if (rst_n) woke <= 1;\n" + flops)}

    def simulate(self, files):
        with tempfile.TemporaryDirectory() as folder:
            cli.write(files, folder)
            subprocess.run(["iverilog", "-g2012", "-o", "sim.vvp", "-f", "sim.f"], cwd=folder, check=True)
            return subprocess.run(["vvp", "sim.vvp"], cwd=folder, capture_output=True, text=True).stdout

    def test_testbench(self):
        self.assertIn("PASS", self.simulate(self.files))
        self.assertIn("async reset", self.simulate(self.bad))

    def test_coverage(self):
        bins, hit, _ = coverage.cover(self.block, self.files)
        self.assertEqual({(g, n) for g, names in bins.items() for n in names} - hit, set())

    def test_proof(self):
        self.assertEqual(prover.split(prover.solve(self.block, self.files)), ([], []))
        self.assertEqual(prover.split(prover.solve(self.block, self.bad))[0], ["reset_a (broken)"])


class Properties(unittest.TestCase):
    def test_names_do_not_clash(self):
        # Registers named after wires that the property file makes up itself.
        names = ("paddr", "access", "live", "was", "mapped_was", "now")
        block = regmap.parse({"block": {"name": "x", "addr_width": 6}, "register": [
            {"name": n, "offset": 4 * i, "field": [{"name": "was", "bits": "3:0", "access": "rw"},
                                                   {"name": "case", "bits": "9:8", "access": "w1c"}]}
            for i, n in enumerate(names)]})
        text = formal.generate(block)
        made = re.findall(r"^\s*(?:input wire|output wire|wire|reg)\s+(?:\[\d+:0\])?\s*(\w+)", text, re.M)
        self.assertEqual(sorted(made), sorted(set(made)))


if __name__ == "__main__":
    unittest.main()
