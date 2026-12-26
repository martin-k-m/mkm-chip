"""Checks on the generator. The two tests that call simulate() need iverilog."""
import copy
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from regforge import __main__ as cli, header, regmap, tb  # noqa: E402

TIMER = tomllib.loads((ROOT / "maps" / "timer.toml").read_text())


def simulate(test, block):
    """The generated testbench must compile without a warning and pass, on both buses."""
    for bus in ("simple", "apb"):
        with tempfile.TemporaryDirectory() as folder:
            cli.write(cli.outputs(block, steps=20, bus=bus), folder)
            build = subprocess.run(["iverilog", "-g2012", "-Wall", "-o", "sim.vvp", "-f", "sim.f"],
                                   cwd=folder, capture_output=True, text=True)
            test.assertEqual((build.returncode, build.stderr), (0, ""))
            run = subprocess.run(["vvp", "sim.vvp"], cwd=folder, capture_output=True, text=True)
            test.assertIn("PASS", run.stdout)


class Validation(unittest.TestCase):
    def rejects(self, message, change):
        data = copy.deepcopy(TIMER)
        change(data, data["register"][0], data["register"][0]["field"])
        with self.assertRaisesRegex(regmap.MapError, message):
            regmap.parse(data)

    def test_bad_maps(self):
        self.rejects("overlaps", lambda d, r, f: f[1].update(bits="1:0"))
        self.rejects("unknown key", lambda d, r, f: f[0].update(acess="rw"))
        self.rejects("does not fit", lambda d, r, f: f[1].update(reset=8))
        self.rejects("access must be", lambda d, r, f: f[0].update(access="wo"))
        self.rejects("multiple of 4", lambda d, r, f: r.update(offset=2))
        self.rejects("offset used twice", lambda d, r, f: r.update(offset=4))
        self.rejects("bad name", lambda d, r, f: r.update(name="my reg"))
        self.rejects("no reset", lambda d, r, f: f[0].update(access="ro", reset=0))
        self.rejects("inside 31:0", lambda d, r, f: f[2].update(bits="32:8"))

    def test_port_name_clash(self):
        def clash(d, r, f):
            r.update(name="a", field=[{"name": "b_c", "bits": "0", "access": "rw"}])
            d["register"][1].update(name="a_b", field=[{"name": "c", "bits": "0", "access": "rw"}])
        self.rejects("same Verilog name", clash)

    def test_macro_name_clash(self):
        # Ports a_b_c_o and a_b_c_i differ, but both fields would be TIMER_A_B_C_SHIFT in C.
        def clash(d, r, f):
            r.update(name="a", field=[{"name": "b_c", "bits": "0", "access": "rw"}])
            d["register"][1].update(name="a_b", field=[{"name": "c", "bits": "1", "access": "ro"}])
        self.rejects("same C macro: .*a_b_c", clash)

    def test_awkward_names_that_are_fine(self):
        # Keywords and the names of internal signals are safe: every generated name gets
        # a prefix or an ending, so none of these is ever used bare.
        data = copy.deepcopy(TIMER)
        data["block"]["name"] = "module"
        for register, name in zip(data["register"], ("input", "wmask", "bus_wr", "clk")):
            register["name"] = name
        data["register"][0]["field"][0]["name"] = "wire"
        simulate(self, regmap.parse(data))

    def test_ro_field_called_set(self):
        # Its port a_set_i looks like the event input of a w1c field called a.
        simulate(self, regmap.parse({"block": {"name": "x", "addr_width": 4}, "register": [
            {"name": "a", "offset": 0, "field": [{"name": "set", "bits": "3:0", "access": "ro"}]}]}))

    def test_register_called_exp(self):
        # The testbench once named an argument exp_a_o, which hid the port exp_a_o.
        def field(name):
            return [{"name": name, "bits": "0", "access": "rw", "reset": 1}]
        data = {"block": {"name": "x", "addr_width": 4}, "register": [
            {"name": "exp", "offset": 0, "field": field("a")},
            {"name": "a_o", "offset": 4, "field": field("b")}]}
        simulate(self, regmap.parse(data))


class Outputs(unittest.TestCase):
    def setUp(self):
        self.block = regmap.parse(TIMER)

    def test_header(self):
        text = header.generate(self.block)
        self.assertIn("#define TIMER_CTRL_RESET  0x00000104u", text)
        self.assertIn("#define TIMER_CTRL_PRESCALE_MASK  0x0000ff00u", text)
        self.assertIn("#define TIMER_STATUS_OFFSET 0x0cu", text)

    def test_model_strobes_and_set_priority(self):
        model = tb.Model(self.block)
        model.clock((0x04, 0x12345678, 0b0010))
        self.assertEqual(model.read(0x04), 0x000056FF)
        model.clock((0x0C, 0x1, 0xF), {0x0C: 0x1})  # clear and set together
        self.assertEqual(model.read(0x0C), 0x1)
        model.clock((0x0C, 0x1, 0xF))
        self.assertEqual(model.read(0x0C), 0x0)

    def test_filelists_name_real_files(self):
        for bus in ("simple", "apb"):
            files = cli.outputs(self.block, bus=bus)
            for listing in ("rtl.f", "sim.f"):
                for line in files[listing].splitlines()[1:]:
                    self.assertIn(line, files)

    def test_apb_reuses_the_register_block(self):
        simple, apb = cli.outputs(self.block), cli.outputs(self.block, bus="apb")
        for name in ("rtl/timer_regs.sv", "include/timer_regs.h"):
            self.assertEqual(simple[name], apb[name])
        self.assertIn("wire access = psel && penable;", apb["rtl/timer_apb.sv"])

    def test_same_input_same_output(self):
        self.assertEqual(cli.outputs(self.block), cli.outputs(self.block))


if __name__ == "__main__":
    unittest.main()
