#!/usr/bin/env python3
"""Plant one bug at a time in the timer RTL. The testbench must fail every time."""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from regforge import __main__ as cli, regmap  # noqa: E402

# (what is broken, correct text in the generated RTL, broken text)
BUGS = [
    ("wrong reset value", "ctrl_mode_o <= 3'h2;", "ctrl_mode_o <= 3'h0;"),
    ("byte strobes ignored",
     "{{8{bus_wstrb[3]}}, {8{bus_wstrb[2]}}, {8{bus_wstrb[1]}}, {8{bus_wstrb[0]}}}", "32'hffffffff"),
    ("reads also write", "bus_valid && bus_write;", "bus_valid;"),
    ("writes ignore bus_valid", "bus_valid && bus_write;", "bus_write;"),
    ("any write clears w1c", "(bus_wdata & wmask) : 32'h0", "wmask : 32'h0"),
    ("clear beats hardware set",
     "(status_done_o & ~clr_status[0]) | status_done_set_i;",
     "(status_done_o | status_done_set_i) & ~clr_status[0];"),
    ("partial address decode", "(bus_addr == 8'h00);", "(bus_addr[3:0] == 4'h0);"),
    ("no error on unmapped address", "bus_err = bus_valid && !", "bus_err = 1'b0 && !"),
    ("field read from wrong bits", "bus_rdata[3:1] = ctrl_mode_o;", "bus_rdata[4:2] = ctrl_mode_o;"),
    ("reset made synchronous", "@(posedge clk or negedge rst_n)", "@(posedge clk)"),
]


def simulate(folder):
    """Compile must succeed: a bug that only breaks the syntax proves nothing."""
    subprocess.run(["iverilog", "-g2012", "-o", "sim.vvp", "-f", "sim.f"], cwd=folder, check=True)
    return subprocess.run(["vvp", "sim.vvp"], cwd=folder, capture_output=True, text=True)


def main():
    files = cli.outputs(regmap.load(ROOT / "maps" / "timer.toml"))
    design = "rtl/timer_regs.sv"
    with tempfile.TemporaryDirectory() as folder:
        cli.write(files, folder)
        clean = simulate(folder)
        if clean.returncode != 0 or "PASS" not in clean.stdout:
            print(clean.stdout)
            return 1  # otherwise every bug would look "caught"
        missed = 0
        for name, good, bad in BUGS:
            assert files[design].count(good) == 1, f"{name}: text to break not found exactly once"
            (Path(folder) / design).write_text(files[design].replace(good, bad))
            result = simulate(folder)
            caught = result.returncode != 0 and "FAIL" in result.stdout
            missed += not caught
            first = next((ln for ln in result.stdout.splitlines() if ln.startswith("FAIL")), "")
            print(f"{'caught' if caught else 'MISSED'}  {name:<30} {first}")
        print(f"{len(BUGS) - missed} of {len(BUGS)} planted bugs caught")
        return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
