#!/usr/bin/env python3
"""Every latch check here must refuse latches and loops, and accept flip-flops.

The real commands run (make synth, fifo_synth.py, both synth.py and soc.synth). Each
runs in a copy of the scripts, where the Verilog is replaced by the designs below.

Usage: python3 tools/test_latches.py                                 (yosys on PATH)
       YOSYS=/path/to/yowasp-yosys python3 tools/test_latches.py     (another yosys)
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YOSYS = shutil.which(os.environ.get("YOSYS", "yosys"))

PORTS = "input clk, input rst_n, input en, input [7:0] d, output reg [7:0] q"
CONNECT = ".clk(clk), .rst_n(rst_n), .en(en), .d(d), .q(w)"
FLOP = "always @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else if (en) q <= q ^ d;"
EDGE = "always @(posedge clk or negedge rst_n) if (!rst_n) q <= d; else "

# A design is (another module or "", the body of the module under test).
# {name} is that module's name.
GOOD = {
    "flip-flop": ("", FLOP),
    # yosys puts the module and parameter names into the cell type.
    "names with latch in them": (
        "module latch_{name} #(parameter LATCH_W = 4) (%s);\n  %s\nendmodule\n" % (PORTS, FLOP),
        "wire [7:0] w; latch_{name} #(.LATCH_W(8)) u(%s); always @* q = w;" % CONNECT),
}
LATCH, LOOP = "selection is not empty", "problems in 'check -assert'"       # why yosys refused
BAD = {
    "plain latch": (LATCH, "", "always @* if (en) q = d;"),
    "latch with reset": (LATCH, "", "always @* if (!rst_n) q = 0; else if (en) q = d;"),
    # Written as a flip-flop, but it follows d while rst_n is low and then holds it.
    "flip-flop that is a latch": (LATCH, "", EDGE + "q <= q;"),
    # Optimization removes this one, so it must be refused right after proc.
    "latch that optimization removes": (LATCH, "", "always @* if (en) q = 8'h55;"),
    "flip-flop that is a set-reset latch": (
        LATCH, "", "always @(posedge clk or posedge en or negedge rst_n) "
                   "if (!rst_n) q <= 0; else if (en) q <= 8'hff; else q <= q;"),
    # A latch only when en is known to be 0, which takes flatten to see.
    "latch that only flatten shows": (
        LATCH, "module sub_{name} (%s);\n  %sif (en) q <= ~d;\nendmodule\n" % (PORTS, EDGE),
        "wire [7:0] w; sub_{name} u(%s); always @* q = w;" % CONNECT.replace(".en(en)", ".en(1'b0)")),
    "set-reset latch from two gates": (
        LOOP, "", "wire a, b; assign a = ~(en | b); assign b = ~(d[0] | a); always @* q = {8{a}};"),
    "loop through another module": (
        LOOP, "module not_{name} (input a, output y);\n  assign y = ~a;\nendmodule\n",
        "wire a, b; not_{name} u(.a(a), .y(b)); assign a = b & en; always @* q = {8{a}};"),
}
# Only mapping to gates shows that this never changes on the clock. The checks that
# map to gates must refuse it; can/tools/synth.py and soc.py do not see it.
GATES = {"latch that only the gates show": (LATCH, "", EDGE + "q <= q | (d & ~d);")}
SCRIPTS = ["Makefile", "tools/fifo_synth.py", "can/tools/synth.py",
           "riscv/tools/rv.py", "riscv/tools/synth.py", "riscv/tools/soc.py"]
MODULES = ["rtl/uart_tx", "rtl/uart_rx", "rtl/async_fifo", "rtl/uart_tx_fifo",
           "can/rtl/can_crc15", "can/rtl/can_btl", "can/rtl/can_txser", "can/rtl/can_bsp",
           "can/rtl/can_fce", "can/rtl/can_node", "riscv/rtl/rv32_core", "riscv/fpga/soc",
           "riscv/fpga/core_pins"]
CORE = "#(parameter PREDICT = 1, LOAD_USE = 1, ALIGN_ADDER = 1, FORWARD = 1) "
PARAMETERS = {"rv32_core": CORE, "core_pins": CORE, "soc": CORE[:-2] + ', PROGRAM = "") '}
# soc.synth counts the block RAM, so its three tops have one.
RAM = ("reg [15:0] ram [0:255];\n"
       "  always @(posedge clk) begin if (en) ram[d] <= {d, q}; word <= ram[q]; end")

SOC_SYNTH = ("import soc; soc.OUT.mkdir(parents=True, exist_ok=True)\n"
             "for top in ('soc', 'rv32_core', 'core_pins'): soc.synth('kept', top, yosys={!r})")
# name: (command, folder, the modules that the check synthesizes, whether it maps to gates)
CHECKS = {
    "make synth": (["make", "synth"], ".", ["uart_tx", "uart_rx"], True),
    "tools/fifo_synth.py": ([sys.executable, "tools/fifo_synth.py"], ".", ["uart_tx_fifo", "async_fifo"], True),
    "can/tools/synth.py": ([sys.executable, "tools/synth.py"], "can",
                           ["can_node", "can_btl", "can_txser", "can_bsp", "can_fce"], False),
    "riscv/tools/synth.py": ([sys.executable, "tools/synth.py"], "riscv", ["rv32_core"], True),
    "riscv/tools/soc.py": ([sys.executable, "-c", SOC_SYNTH.format(YOSYS)], "riscv/tools",
                           ["soc", "rv32_core", "core_pins"], False),
}


def design(name, other, body, ram):
    ports = PORTS + ", output reg other"
    # One good flip-flop beside the block under test, as a real design has.
    body = body.replace("{name}", name) + "\n  always @(posedge clk) other <= other ^ d[0];"
    if ram:
        ports, body = ports + ", output reg [15:0] word", f"{body}\n  {RAM}"
    return f"{other.replace('{name}', name)}module {name} {PARAMETERS.get(name, '')}({ports});\n  {body}\nendmodule\n"


def run(check, module=None, other="", body=FLOP):
    """Run one check in a fresh copy, with this design in one module. Returns (code, output)."""
    command, folder, _, _ = CHECKS[check]
    (ROOT / "build").mkdir(exist_ok=True)
    # Inside the repository: the yowasp yosys cannot see the system /tmp.
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as temp:
        copy = Path(temp)
        for path in SCRIPTS:
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, copy / path)
        for path in MODULES:
            name = Path(path).name
            ram = check == "riscv/tools/soc.py" and name in CHECKS[check][2]
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            (copy / f"{path}.v").write_text(design(name, *((other, body) if name == module else ("", FLOP)), ram))
        (copy / "path").mkdir()
        (copy / "path/yosys").symlink_to(YOSYS)          # the scripts call "yosys"
        env = dict(os.environ, PATH=f"{copy / 'path'}{os.pathsep}{os.environ['PATH']}")
        done = subprocess.run(command, cwd=copy / folder, env=env, capture_output=True, text=True, timeout=300)
        return done.returncode, done.stdout + done.stderr


class Latches(unittest.TestCase):
    def test_flip_flops_are_accepted(self):
        for check, (_, _, modules, _) in CHECKS.items():
            for kind, (other, body) in GOOD.items():
                with self.subTest(check=check, design=kind):
                    code, output = run(check, modules[0], other, body)
                    self.assertEqual(code, 0, output[-2000:])

    def refused(self, check, module, kind, reason, other, body):
        with self.subTest(check=check, module=module, design=kind):
            code, output = run(check, module, other, body)
            self.assertNotEqual(code, 0, "accepted it")
            self.assertIn(reason, output, output[-2000:])         # refused for this reason, not another

    def test_latches_and_loops_are_refused(self):
        for check, (_, _, modules, gates) in CHECKS.items():
            for kind, case in {**BAD, **(GATES if gates else {})}.items():
                self.refused(check, modules[0], kind, *case)

    def test_every_module_is_checked(self):
        kind = "latch that optimization removes"                  # only the check itself refuses it
        for check, (_, _, modules, gates) in CHECKS.items():
            for module in modules[1:]:
                for name, case in {kind: BAD[kind], **(GATES if gates else {})}.items():
                    self.refused(check, module, name, *case)


if __name__ == "__main__":
    if not YOSYS:
        sys.exit("test_latches: no yosys found")
    print(subprocess.run([YOSYS, "-V"], capture_output=True, text=True, check=True).stdout.strip(), flush=True)
    unittest.main()
