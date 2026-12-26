#!/usr/bin/env python3
"""Every latch check here must refuse three kinds of latch and accept a flip-flop.

The real commands run (make synth, fifo_synth.py, both synth.py and soc.synth). Each
runs in a copy of the scripts, where the Verilog is replaced by the designs below.

Usage: python3 tools/test_latches.py                                 (yosys on PATH)
       YOSYS=/path/to/yowasp-yosys python3 tools/test_latches.py     (another yosys)
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YOSYS = shutil.which(os.environ.get("YOSYS", "yosys"))

FLOP = "always @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else if (en) q <= q ^ d;"
LATCHES = {
    "plain latch": "always @* if (en) q = d;",
    "latch with reset": "always @* if (!rst_n) q = 0; else if (en) q = d;",
    # Written as a flip-flop, but it follows d while rst_n is low and then holds it.
    "flip-flop that is a latch": "always @(posedge clk or negedge rst_n) if (!rst_n) q <= d; else q <= q;",
}

SCRIPTS = ["Makefile", "tools/fifo_synth.py", "can/tools/synth.py",
           "riscv/tools/rv.py", "riscv/tools/synth.py", "riscv/tools/soc.py"]
MODULES = ["rtl/uart_tx", "rtl/uart_rx", "rtl/async_fifo", "rtl/uart_tx_fifo",
           "can/rtl/can_crc15", "can/rtl/can_btl", "can/rtl/can_txser", "can/rtl/can_bsp",
           "can/rtl/can_fce", "can/rtl/can_node", "riscv/rtl/rv32_core", "riscv/fpga/soc"]
# The parameters that the scripts set, and a block RAM, because soc.synth counts it.
PARAMETERS = {
    "rv32_core": "#(parameter PREDICT = 1) ",
    "soc": '#(parameter PREDICT = 1, LOAD_USE = 1, ALIGN_ADDER = 1, FORWARD = 1, PROGRAM = "") ',
}
RAM = ("reg [15:0] ram [0:255];\n"
       "  always @(posedge clk) begin if (en) ram[d] <= {d, q}; word <= ram[q]; end")

SOC_SYNTH = "import soc; soc.OUT.mkdir(parents=True, exist_ok=True); soc.synth('kept', yosys={!r})"
# name: (command, folder, the modules to put a latch in)
CHECKS = {
    "make synth": (["make", "synth"], ".", ["uart_tx", "uart_rx"]),
    "tools/fifo_synth.py": ([sys.executable, "tools/fifo_synth.py"], ".", ["uart_tx_fifo"]),
    "can/tools/synth.py": ([sys.executable, "tools/synth.py"], "can", ["can_node"]),
    "riscv/tools/synth.py": ([sys.executable, "tools/synth.py"], "riscv", ["rv32_core"]),
    "riscv/tools/soc.py": ([sys.executable, "-c", SOC_SYNTH.format(YOSYS)], "riscv/tools", ["soc"]),
}


def design(name, body):
    ports = "input clk, input rst_n, input en, input [7:0] d, output reg [7:0] q, output reg other"
    # One good flip-flop beside the block under test, as a real design has.
    body = f"{body}\n  always @(posedge clk) other <= other ^ d[0];"
    if name == "soc":
        ports, body = ports + ", output reg [15:0] word", f"{body}\n  {RAM}"
    return f"module {name} {PARAMETERS.get(name, '')}({ports});\n  {body}\nendmodule\n"


def run(check, latch_in=None, body=FLOP):
    """Run one check in a fresh copy. Returns (exit code, output)."""
    command, folder, _ = CHECKS[check]
    (ROOT / "build").mkdir(exist_ok=True)
    # Inside the repository: the yowasp yosys cannot see the system /tmp.
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as temp:
        copy = Path(temp)
        for path in SCRIPTS:
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, copy / path)
        for path in MODULES:
            name = Path(path).name
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            (copy / f"{path}.v").write_text(design(name, body if name == latch_in else FLOP))
        (copy / "riscv/fpga/core_pins.v").write_text("// not used here\n")
        (copy / "path").mkdir()
        (copy / "path/yosys").symlink_to(YOSYS)          # the scripts call "yosys"
        env = dict(os.environ, PATH=f"{copy / 'path'}{os.pathsep}{os.environ['PATH']}")
        done = subprocess.run(command, cwd=copy / folder, env=env, capture_output=True, text=True, timeout=300)
        return done.returncode, done.stdout + done.stderr


class Latches(unittest.TestCase):
    def test_flip_flop_is_accepted(self):
        for check in CHECKS:
            with self.subTest(check):
                code, output = run(check)
                self.assertEqual(code, 0, output[-2000:])

    def test_every_latch_is_refused(self):
        for check, (_, _, modules) in CHECKS.items():
            for module in modules:
                for kind, body in LATCHES.items():
                    with self.subTest(check=check, module=module, latch=kind):
                        code, output = run(check, module, body)
                        self.assertNotEqual(code, 0, "accepted a latch")
                        # Refused for this reason, not for another one.
                        self.assertTrue(re.search("selection is not empty|a latch was inferred", output),
                                        output[-2000:])


if __name__ == "__main__":
    if not YOSYS:
        sys.exit("test_latches: no yosys found")
    print(subprocess.run([YOSYS, "-V"], capture_output=True, text=True, check=True).stdout.strip(), flush=True)
    unittest.main()
