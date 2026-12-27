"""The checks in scripts/formal.py and scripts/coverage.py must not pass by accident."""
import contextlib
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        bins, hit, _, passed = coverage.cover(self.block, self.files)
        self.assertTrue(passed)
        self.assertEqual({(g, n) for g, names in bins.items() for n in names} - hit, set())

    def test_proof(self):
        self.assertEqual(prover.split(prover.solve(self.block, self.files)), ([], []))
        # This reset loads the flip-flop from itself. Yosys may call that a logic loop and stop before the proof.
        try:
            said = prover.split(prover.solve(self.block, self.bad))[0]
        except SystemExit as stop:
            said = re.findall("logic loop", str(stop))[:1]
        self.assertIn(said, (["reset_a (broken)"], ["logic loop"]))


class BrokenBlocks(unittest.TestCase):
    """Blocks that a check once accepted. An independent reader found them."""

    def setUp(self):
        self.block = regmap.load(ROOT / "maps" / "timer.toml")
        self.files = cli.outputs(self.block, bus="apb")

    def broken(self, file, good, bad):
        self.assertEqual(self.files[file].count(good), 1)
        return {**self.files, file: self.files[file].replace(good, bad)}

    def refused(self, message, files):
        with self.assertRaisesRegex(SystemExit, message):
            prover.solve(self.block, files, ends=("ok",))

    def test_wrong_clock(self):
        for edge in ("negedge clk", "posedge bus_write"):
            with self.subTest(edge):
                self.refused("selection is not empty", self.broken(
                    "rtl/timer_regs.sv", "@(posedge clk or", f"@({edge} or"))

    def test_latch(self):
        self.refused("selection is not empty", self.broken(
            "rtl/timer_apb.sv", "assign pslverr = bus_err;",
            "logic e;\n  always_latch if (psel) e = bus_err;\n  assign pslverr = e;"))

    def test_two_drivers(self):
        self.refused("Found [0-9]+ problems in 'check -assert'", self.broken(
            "rtl/timer_apb.sv", "endmodule", "  assign pslverr = bus_err & !pwdata[7];\nendmodule"))

    def test_coverage_of_a_failing_block(self):
        # Every bin is hit, but the testbench fails. The command must fail too.
        bad = self.broken("rtl/timer_regs.sv", "(bus_addr == 8'h00);", "(bus_addr == 8'h00) || (bus_addr == 8'h9c);")
        for files, code in ((self.files, 0), (bad, 1)):
            with mock.patch.object(coverage.cli, "outputs", return_value=files), \
                    mock.patch.object(sys, "argv", ["coverage.py", str(ROOT / "maps" / "timer.toml")]), \
                    contextlib.redirect_stdout(io.StringIO()) as text:
                self.assertEqual(coverage.main(), code)
            self.assertIn("667 of 667", text.getvalue())

    def test_write_0_needs_the_strobe(self):
        # The flag is set. A write of 0 with every strobe off must not count as "write 0 keeps".
        def clock(**pins):
            idle = {n: 0 for n in coverage.BUS} | {"rst_n": 1}
            words = {r.offset: {"now": 0, "sets": 0, "ro": 0} for r in self.block.registers}
            words[0x0C]["now"] = 1
            return {**idle, **words, **pins}
        for strobe, expected in ((0b0000, False), (0b1110, False), (0b0001, True)):
            write = clock(psel=1, penable=1, pwrite=1, paddr=0x0C, pstrb=strobe)
            with self.subTest(strobe), mock.patch.object(coverage, "simulate", return_value=(True, [write])):
                hit = coverage.cover(self.block, self.files)[1]
                self.assertEqual(("w1c bit", "write 0 keeps status[0]") in hit, expected)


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
