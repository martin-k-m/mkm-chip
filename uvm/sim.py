"""Generate the APB register block, compile it with Icarus, run the testbench."""
import json
import os
import sys
from pathlib import Path

from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
REGFORGE = HERE.parent / "regforge"
BUILD = HERE / "build"

sys.dont_write_bytecode = True  # leave no __pycache__ in regforge/
sys.path.insert(0, str(REGFORGE))
from regforge import __main__ as regforge_cli, regmap  # noqa: E402


def generate(map_name, folder, bug=None):
    """Write the RTL for one map. bug is (file, correct text, broken text)."""
    block = regmap.load(REGFORGE / "maps" / f"{map_name}.toml")
    files = regforge_cli.outputs(block, bus="apb")
    rtl = {name: text for name, text in files.items() if name.startswith("rtl/")}
    if bug:
        name, good, bad = bug
        assert rtl[name].count(good) == 1, f"text to break not found exactly once: {good}"
        rtl[name] = rtl[name].replace(good, bad)
    regforge_cli.write(rtl, folder)
    return [folder / name for name in rtl]


def simulate(map_name, label, *, seed=1, transfers=2000, constrained=True,
             bug=None, faulty_driver=""):
    """Run once and return the testbench's report."""
    folder = BUILD / label
    folder.mkdir(parents=True, exist_ok=True)
    report = folder / "report.json"
    report.unlink(missing_ok=True)
    top = f"{map_name}_apb"
    runner = get_runner("icarus")
    runner.build(sources=generate(map_name, folder, bug), hdl_toplevel=top, build_dir=folder,
                 build_args=["-g2012"], timescale=("1ns", "1ns"), always=True,
                 log_file=folder / "build.log")
    env = {
        "MAP_FILE": str(REGFORGE / "maps" / f"{map_name}.toml"),
        "REPORT": str(report),
        "SEED": str(seed),
        "TRANSFERS": str(transfers),
        "CONSTRAINED": "1" if constrained else "0",
        "FAULTY_DRIVER": faulty_driver,
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    runner.test(hdl_toplevel=top, test_module="env", build_dir=folder, extra_env=env,
                log_file=folder / "sim.log", results_xml=str(folder / "results.xml"))
    if not report.exists():  # the testbench itself crashed
        sys.exit((folder / "sim.log").read_text()[-4000:])
    return json.loads(report.read_text())
