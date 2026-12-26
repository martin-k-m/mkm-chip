"""scripts/synth.tcl must refuse every kind of latch and accept a flip-flop. Needs yosys."""
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "synth.tcl"

PORTS = "input logic clk, rst_n, en, input logic [7:0] d, output logic [7:0] q"
FLOP = "always_ff @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else if (en) q <= d;"
LATCHES = {
    "plain latch": "always_latch if (en) q = d;",
    # $dlatch in Yosys 0.52, $adlatch in 0.72.
    "latch with reset": "always_latch if (!rst_n) q = 0; else if (en) q = d;",
    # Written as a flip-flop, but it follows d while rst_n is low and then holds it.
    # Yosys sees that it is a latch only during synth.
    "flip-flop that is a latch": "always_ff @(posedge clk or negedge rst_n) if (!rst_n) q <= d; else q <= q;",
    # Set by en and cleared by rst_n at any time, never changed by the clock: a $sr cell.
    "flip-flop that is a set-reset latch": "always_ff @(posedge clk or posedge en or negedge rst_n) "
                                           "if (!rst_n) q <= 0; else if (en) q <= 8'hff; else q <= q;",
}
# Yosys puts the module and parameter names into the cell type. A good design must
# not be refused because a name has "latch" in it.
NAMED = (f"module latch_sync #(parameter LATCH_W = 8) ({PORTS});\n  {FLOP}\nendmodule\n",
         "latch_sync #(.LATCH_W(8)) u(.clk(clk), .rst_n(rst_n), .en(en), .d(d), .q(q));")


class Latches(unittest.TestCase):
    def synth(self, body, other=""):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "dut.sv").write_text(f"{other}module dut({PORTS});\n  {body}\nendmodule\n")
            (Path(folder) / "rtl.f").write_text("// one file\ndut.sv\n")
            result = subprocess.run(["yosys", "-q", "-c", SCRIPT], cwd=folder, capture_output=True, text=True)
            return result.returncode, result.stdout + result.stderr

    def test_flip_flop_is_accepted(self):
        code, output = self.synth(FLOP)
        self.assertEqual(code, 0, output)

    def test_latch_in_a_name_is_not_a_latch(self):
        code, output = self.synth(NAMED[1], NAMED[0])
        self.assertEqual(code, 0, output)

    def test_every_latch_is_refused(self):
        for name, body in LATCHES.items():
            with self.subTest(name):
                code, output = self.synth(body)
                self.assertNotEqual(code, 0, "synth.tcl accepted a latch")
                self.assertIn("selection is not empty", output)  # refused for this reason, not another


if __name__ == "__main__":
    unittest.main()
