"""The filelist generator. Order needs only Python; RealTops needs iverilog and yosys."""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from regforge import filelist  # noqa: E402
from regforge.filelist import FilelistError, order  # noqa: E402


class Order(unittest.TestCase):
    """make practice"""

    def test_dependencies_come_first(self):
        self.assertEqual(order({"top": ["mid"], "mid": ["leaf"], "leaf": []}, "top"),
                         ["leaf", "mid", "top"])

    def test_only_what_the_top_needs(self):
        self.assertEqual(order({"a": [], "b": ["a"], "other": ["b"]}, "b"), ["a", "b"])

    def test_shared_unit_once_and_before_both_users(self):
        # Two units need crc. That is not a cycle, and crc must not appear twice.
        needs = {"node": ["tx", "rx"], "tx": ["crc"], "rx": ["crc"], "crc": []}
        self.assertEqual(order(needs, "node"), ["crc", "tx", "rx", "node"])

    def test_near_and_far_user_of_one_unit(self):
        # top uses pkg directly and through b. Turning a level by level walk around gets this wrong.
        needs = {"top": ["pkg", "b"], "b": ["c"], "c": ["pkg"], "pkg": []}
        self.assertEqual(order(needs, "top"), ["pkg", "c", "b", "top"])

    def test_cycle_is_named(self):
        # x is finished before the walk goes on to b, so x is not part of the circle.
        needs = {"top": ["a"], "a": ["x", "b"], "b": ["c"], "c": ["a"], "x": []}
        with self.assertRaisesRegex(FilelistError, "a -> b -> c -> a"):
            order(needs, "top")

    def test_unit_that_needs_itself(self):
        with self.assertRaisesRegex(FilelistError, "a -> a"):
            order({"a": ["a"]}, "a")

    def test_unknown_unit(self):
        with self.assertRaisesRegex(FilelistError, "unknown unit 'uart'.*top"):
            order({"top": ["uart"]}, "top")
        with self.assertRaisesRegex(FilelistError, "unknown unit 'nope'"):
            order({"top": []}, "nope")


class Manifest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name in ("a.v", "b.v"):
            (self.folder / name).write_text("")

    def run_on(self, text, *tops):
        """Returns (exit code, what it printed on stderr)."""
        (self.folder / "m.toml").write_text('root = "."\n' + text)
        result = subprocess.run([sys.executable, "-m", "regforge.filelist", self.folder / "m.toml", *tops,
                                 "-o", self.folder / "out"], cwd=ROOT, capture_output=True, text=True)
        return result.returncode, result.stderr

    def test_errors_are_clear_and_write_nothing(self):
        good = '[unit.a]\nfiles = ["a.v"]\n'
        for text, message in [
                (good + '[unit.b]\nfiles = ["gone.v"]', "b: file not found: gone.v"),
                (good + '[unit.b]\nfiles = ["b.v"]\nneeds = ["c"]', "unknown unit 'c', needed by b"),
                ('[unit.a]\nfiles = ["a.v"]\nneeds = ["b"]\n[unit.b]\nfiles = ["b.v"]\nneeds = ["a"]',
                 "dependency cycle: a -> b -> a"),
                (good + "need = []", "unknown key ['need']"),
                ('[unit.a]\nfiles = "a.v"', "must be lists"),
                ("[unit.a]\nneeds = []", "must be lists"),
                ("[unit.a]\nfiles = []", "a: no files")]:
            code, stderr = self.run_on(text)
            self.assertEqual(code, 1, text)
            self.assertIn(message, stderr)
            self.assertNotIn("Traceback", stderr)
            self.assertFalse((self.folder / "out").exists())

    def test_file_in_two_units_is_listed_once(self):
        code, _ = self.run_on('[unit.a]\nfiles = ["a.v"]\n[unit.b]\nfiles = ["./a.v", "b.v"]\nneeds = ["a"]', "b")
        self.assertEqual(code, 0)
        self.assertEqual((self.folder / "out/b.f").read_text().splitlines()[1:], ["a.v", "b.v"])

    def test_order_matters_to_the_tools(self):
        # Modules may come in any order. A SystemVerilog package may not.
        (self.folder / "a.v").write_text("package p; localparam int W = 8; endpackage\n")
        (self.folder / "b.v").write_text("module b (output logic [p::W-1:0] q); assign q = 0; endmodule\n")
        code, _ = self.run_on('[unit.b]\nfiles = ["b.v"]\nneeds = ["a"]\n[unit.a]\nfiles = ["a.v"]', "b")
        self.assertEqual(code, 0)
        names = (self.folder / "out/b.f").read_text().splitlines()[1:]
        self.assertEqual(elaborate(self.folder, "b", names), {"iverilog": True, "yosys": True})
        self.assertEqual(elaborate(self.folder, "b", names[::-1]), {"iverilog": False, "yosys": False})


def elaborate(folder, top, names):
    """Can each tool build the whole design from exactly these files?"""
    reads = "".join(f"read_verilog -sv {name}; " for name in names)
    commands = {"iverilog": ["iverilog", "-g2012", "-t", "null", "-s", top, *names],
                "yosys": ["yosys", "-q", "-p", f"{reads}hierarchy -check -top {top}"]}
    return {tool: subprocess.run(command, cwd=folder, capture_output=True).returncode == 0
            for tool, command in commands.items()}


class RealTops(unittest.TestCase):
    """Every list made from filelists.toml is complete, and has no file too many."""

    def test_each_list_works_and_needs_every_file(self):
        root, files, _ = filelist.load(ROOT / "filelists.toml")
        both, neither = {"iverilog": True, "yosys": True}, {"iverilog": False, "yosys": False}
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name in ("rtl", "riscv", "can"):
                (folder / name).symlink_to((root / name).resolve())
            # soc.v loads a program at the start. Compiling one needs a RISC-V compiler; zeros do here.
            (folder / "hello.hex").write_text("00000000\n" * 1024)
            with contextlib.redirect_stdout(io.StringIO()):
                code = filelist.main([str(ROOT / "filelists.toml"), "-o", str(folder)])
            self.assertEqual(code, 0)
            for top in files:
                names = [line for line in (folder / f"{top}.f").read_text().splitlines() if line[:2] != "//"]
                self.assertEqual(len(names), len(set(names)))
                self.assertEqual(elaborate(folder, top, names), both, top)
                for dropped in names:
                    with self.subTest(top=top, dropped=dropped):
                        left = [name for name in names if name != dropped]
                        if left:
                            self.assertEqual(elaborate(folder, top, left), neither)


if __name__ == "__main__":
    unittest.main()
