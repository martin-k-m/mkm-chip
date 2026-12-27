"""Tests for memsel.py. The Verilog tests need iverilog and yosys."""
import contextlib
import io
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import memsel
from memsel import Macro, Spec

HERE = Path(__file__).parent
SMALL = {p: Macro(f"small_{p}", p, 8, 4, 10, 100) for p in ("1rw", "1r1w")}

# Inputs change on the falling edge, so nothing races with the rising edge.
# "words" is the reference: one plain array, with no banks and no columns.
TESTBENCH = """
module tb;
  localparam AW = %(aw)d, W = %(width)d, CAPACITY = %(capacity)d, ONE_PORT = %(one_port)d;
  reg clk = 0, wr = 0, rd = 0, checking = 0;
  reg [AW-1:0] waddr = 0, raddr = 0;
  reg [W-1:0] wdata = 0, expected;
  reg [W-1:0] words [0:(1<<AW)-1];
  wire [W-1:0] rdata;
  integer i, errors = 0, reads = 0, same = 0, idle = 0;
  %(dut)s
  always #5 clk = ~clk;

  always @(posedge clk) begin
    if (rd) begin
      expected <= raddr < CAPACITY ? words[raddr] : 0;
      checking <= 1;
      reads = reads + 1;
      if (wr && waddr == raddr) same = same + 1;
    end else if (checking) idle = idle + 1;
    if (wr) words[waddr] <= wdata;
  end

  task step(input do_write, input do_read, input [AW-1:0] wa, input [AW-1:0] ra);
    begin
      wr = do_write; rd = do_read; waddr = wa; raddr = ra;
      for (i = 0; i < W; i = i + 1) wdata[i] = $random;
      @(negedge clk);
      if (checking && rdata !== expected) errors = errors + 1;
    end
  endtask

  integer n;
  reg w, r;
  reg [AW-1:0] a, b;
  initial begin
    @(negedge clk);
    for (n = 0; n < (1 << AW); n = n + 1) step(1, 0, n, 0);
    for (n = 0; n < (1 << AW); n = n + 1) step(0, 1, 0, n);
    for (n = 0; n < 4000; n = n + 1) begin
      w = $random; r = $random; a = $random; b = $random;
      if (ONE_PORT && w) r = 0;
      if (n %% 4 == 0) b = a;
      step(w, r, a, b);
    end
    for (n = 0; n < (1 << AW); n = n + 1) step(0, 1, 0, n);
    $display("%%s reads=%%0d same=%%0d idle=%%0d", errors ? "FAIL" : "PASS", reads, same, idle);
    $finish;
  end
endmodule
"""


def build(spec, macro):
    best = memsel.evaluate(spec, macro, 0)
    return best, memsel.emit_wrapper(spec, best), memsel.emit_model(macro)


def simulate(spec, best, wrapper, model):
    """Run the Verilog against the reference. Returns the line that it prints."""
    one_port = spec.ports == "1rw"
    # In a cycle with no read or write, en is 0 and we is random: nothing may be stored.
    pins = (".en(wr || rd), .we(wr || (!rd && wdata[0])), .addr(wr ? waddr : raddr)" if one_port else
            ".we(wr), .waddr(waddr), .re(rd), .raddr(raddr)")
    bench = TESTBENCH % {
        "aw": memsel.address_bits(spec.depth), "width": spec.width, "one_port": one_port,
        "capacity": best.rows * best.macro.depth,
        "dut": f"{memsel.wrapper_name(spec)} dut (.clk(clk), {pins}, .wdata(wdata), .rdata(rdata));"}
    with tempfile.TemporaryDirectory() as folder:
        source, program = Path(folder, "all.v"), Path(folder, "sim")
        source.write_text(wrapper + model + bench)
        subprocess.run(["iverilog", "-g2005", "-Wall", "-Wno-timescale", "-o", program, source],
                       check=True, timeout=60)
        return subprocess.run(["vvp", "-n", program], check=True, timeout=60,
                              capture_output=True, text=True).stdout.strip()


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = memsel.main([str(a) for a in args])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Test1Tiling(unittest.TestCase):
    """The practice step in README.md. It runs first."""

    def test_tiling(self):
        for asked, answer in [
            ((256, 32, 256, 32), (1, 1)),   # exact
            ((1, 1, 256, 32), (1, 1)),      # much smaller than one macro
            ((257, 32, 256, 32), (2, 1)),   # one word too many
            ((256, 33, 256, 32), (1, 2)),   # one bit too many
            ((1000, 40, 256, 16), (4, 3)),
        ]:
            self.assertEqual(memsel.tiling(*asked), answer,
                             f"tiling{asked} should return (rows, cols) = {answer}")


class Test2Selection(unittest.TestCase):
    def pick(self, spec, *macros, mux=10):
        candidates = [memsel.evaluate(spec, m, mux) for m in macros]
        best = memsel.choose(candidates)
        return best and best.macro.name

    def test_numbers_of_one_candidate(self):
        c = memsel.evaluate(Spec(20, 7, "1rw", 500), SMALL["1rw"], 30)
        # 3 rows need 2 mux levels: 100 + 2 * 30. 6 macros of 32 bits hold 140 bits.
        self.assertEqual((c.rows, c.cols, c.area, c.delay_ps, c.wasted_bits, c.problems),
                         (3, 2, 60, 160, 52, ()))

    def test_speed_limit_is_inclusive(self):
        self.assertEqual(self.pick(Spec(16, 4, "1rw", 110), SMALL["1rw"]), "small_1rw")
        self.assertIsNone(self.pick(Spec(16, 4, "1rw", 109), SMALL["1rw"]))

    def test_wrong_ports(self):
        self.assertIsNone(self.pick(Spec(8, 4, "1rw", 999), SMALL["1r1w"]))

    def test_smallest_area_wins_over_speed(self):
        self.assertEqual(self.pick(Spec(8, 4, "1rw", 999), Macro("fast", "1rw", 8, 4, 11, 1),
                                   Macro("small", "1rw", 8, 4, 10, 900)), "small")

    def test_tie_break(self):
        spec = Spec(8, 8, "1rw", 999)
        slow = Macro("a_slow", "1rw", 8, 8, 20, 101)
        two = Macro("b_two", "1rw", 8, 4, 10, 100)
        one = Macro("d_one", "1rw", 8, 8, 20, 100)
        same = Macro("c_one", "1rw", 8, 8, 20, 100)
        self.assertEqual(self.pick(spec, slow, two), "b_two")         # faster
        self.assertEqual(self.pick(spec, slow, two, one), "d_one")    # fewer macros
        self.assertEqual(self.pick(spec, one, same, two), "c_one")    # name
        self.assertEqual(self.pick(spec, two, same, one), "c_one")    # order does not matter

    def test_nothing_fits(self):
        code, out, err = run_main("--depth", 64, "--width", 8, "--ports", "1rw", "--max-ns", "0.1")
        self.assertEqual(code, 1)
        self.assertIn("too slow", out)
        self.assertIn("no macro fits", err)

    def test_bad_input(self):
        good = {"--depth": 64, "--width": 8, "--ports": "1rw", "--max-ns": "1"}
        for flag, value in [("--depth", 0), ("--depth", -5), ("--depth", "x"), ("--width", 0),
                            ("--ports", "2rw"), ("--max-ns", 0), ("--max-ns", "nan"),
                            ("--max-ns", "inf"), ("--max-ns", "fast"), ("--macros", "missing.toml"),
                            ("--max-ns", "1e400"), ("--max-ns", "1e100000000"),
                            ("--depth", "99999999999999999999"), ("--depth", 65537),
                            ("--width", 1025), ("--out", HERE / "Makefile")]:
            with self.subTest(flag=flag, value=value):
                args = [x for pair in {**good, flag: value}.items() for x in pair]
                code, _, err = run_main(*args)
                self.assertEqual(code, 2)
                self.assertRegex(err, r"error: .+\n\Z")

    def test_limit_in_ps_is_exact(self):
        self.assertEqual(memsel.ns_to_ps("1.001"), 1001)

    def test_limit_below_1_ps(self):
        good = ["--depth", 64, "--width", 8, "--ports", "1rw", "--max-ns"]
        code, _, err = run_main(*good, "0.0009")  # cut to 1 ps steps this would be 0
        self.assertEqual(code, 2)
        self.assertIn("argument --max-ns: must be a time from 0.001 to 1000 ns", err)
        self.assertEqual(run_main(*good, "0.001")[0], 1)  # allowed, but no macro fits

    def test_bad_macro_file(self):
        text = (HERE / "macros.toml").read_text()
        for old, new, message in [
                ("depth = 256", "depth = 300", "power of two"),
                ("area = 750", "area = 0", "area must be"),
                ("area = 750", "area = nan", "area must be"),
                ("width = 16", "width = 16.5", "width must be"),
                ("width = 16", "", "needs exactly"),
                ('ports = "1rw"', 'ports = "3w"', "ports must be"),
                ("fake_1rw_256x32", "fake_1rw_256x16", "same name"),
                ("fake_1rw_256x16", "../escaped", "name must be"),
                ("fake_1rw_256x16", "my macro-1", "name must be"),
                ("fake_1rw_256x16", "module", "name must be"),
                ("mux_level_ps = 80", 'mux_level_ps = "80"', "mux_level_ps must be"),
                ("mux_level_ps = 80", "mux_level_ps = -80", "mux_level_ps must be"),
                ("mux_level_ps = 80", "", "mux_level_ps must be"),
                (text, "", "no [[macro]] entries")]:
            with self.subTest(new=new), tempfile.TemporaryDirectory() as folder:
                path = Path(folder, "macros.toml")
                self.assertIn(old, text)
                path.write_text(text.replace(old, new, 1))
                code, _, err = run_main("--depth", 8, "--width", 8, "--ports", "1rw",
                                        "--max-ns", 1, "--macros", path)
                self.assertEqual(code, 2)
                self.assertRegex(err, r"\Aerror: .+\n\Z")  # one line
                self.assertIn(message, err)

    def test_report_columns_stay_apart_at_the_largest_size(self):
        code, out, _ = run_main("--depth", memsel.MAX_DEPTH, "--width", memsel.MAX_WIDTH,
                                "--ports", "1r1w", "--max-ns", 1000)
        self.assertEqual(code, 0)
        rows = out.strip().split("\n")[4:]
        self.assertEqual(len(rows), len(memsel.load_macros(HERE / "macros.toml")[0]))
        for row in rows:
            self.assertRegex(row, r"^\S+ +\d+ x \d+ +\d+ +\d+\.\d{3} +\d+  [A-Cr]")

    def test_report_in_readme_is_real_and_files_are_written(self):
        with tempfile.TemporaryDirectory() as folder:
            code, out, _ = run_main("--depth", 1000, "--width", 40, "--ports", "1rw",
                                    "--max-ns", "0.75", "--out", folder)
            self.assertEqual(code, 0)
            self.assertIn(out, (HERE / "README.md").read_text())
            files = {p.name: p.read_text() for p in Path(folder).iterdir()}
        self.assertEqual(set(files), {"mem_1000x40_1rw.v", "fake_1rw_512x32_sim.v"})
        for text in [out, *files.values()]:
            self.assertIn("MADE-UP MACROS", text)


class Test3Verilog(unittest.TestCase):
    def check(self, spec, macro, shape):
        best, wrapper, model = build(spec, macro)
        self.assertEqual((best.rows, best.cols), shape)
        result = simulate(spec, best, wrapper, model)
        self.assertTrue(result.startswith("PASS"), result)
        counts = dict(re.findall(r"(\w+)=(\d+)", result))
        self.assertGreater(int(counts["reads"]), 500)
        self.assertGreater(int(counts["idle"]), 100)  # read data must hold when there is no read
        if spec.ports == "1r1w":
            self.assertGreater(int(counts["same"]), 100)  # read and write of one address

    def test_shapes(self):
        for ports, macro in SMALL.items():
            for depth, width, shape in [
                (8, 4, (1, 1)),     # one macro exactly
                (5, 3, (1, 1)),     # smaller than one macro
                (1, 1, (1, 1)),
                (8, 8, (1, 2)),     # wider
                (32, 4, (4, 1)),    # deeper
                (16, 12, (2, 3)),   # both
                (20, 4, (3, 1)),    # 3 banks: addresses 24 to 31 have no bank
                (37, 11, (5, 3)),   # nothing is a power of two
            ]:
                with self.subTest(ports=ports, depth=depth, width=width):
                    self.check(Spec(depth, width, ports, 999), macro, shape)

    def test_every_macro_in_the_list(self):
        for macro in memsel.load_macros(HERE / "macros.toml")[0]:
            with self.subTest(macro=macro.name):
                spec = Spec(macro.depth + 1, macro.width + 1, macro.ports, 9999)
                self.check(spec, macro, (2, 2))

    def test_read_mux_is_a_tree(self):
        """yosys counts the gates on the longest path. Twice the rows: about one more."""
        lengths = []
        for rows in (2, 4, 8, 16, 32, 64):
            spec = Spec(rows * 8, 4, "1r1w", 999)
            _, wrapper, model = build(spec, SMALL["1r1w"])
            with tempfile.TemporaryDirectory() as folder:
                Path(folder, "wrapper.v").write_text(wrapper)
                Path(folder, "macro.v").write_text(model)
                text = subprocess.run(  # -lib: the macro is a black box
                    ["yosys", "-p", "read_verilog -lib macro.v; read_verilog wrapper.v; "
                     f"synth -top {memsel.wrapper_name(spec)}; ltp -noff"],
                    cwd=folder, check=True, timeout=60, capture_output=True, text=True).stdout
            lengths.append(int(re.search(r"Longest topological path.*length=(\d+)", text)[1]))
        for before, after in zip(lengths, lengths[1:]):
            self.assertLessEqual(after - before, 2, lengths)
        self.assertLessEqual(lengths[-1] - lengths[0], 8, lengths)  # 5 doublings

    def test_testbench_catches_broken_verilog(self):
        for ports, macro in SMALL.items():
            spec = Spec(20, 8, ports, 999)
            best, wrapper, model = build(spec, macro)
            # Each bug: name, what to find, what to put there.
            bugs = [
                ("bank select not registered",
                 r"always @\(posedge clk\) if \(.*\) read_bank <=", "always @* read_bank ="),
                ("bank select moves without a read", r"if \(.*\) read_bank", "read_bank"),
                ("write data columns swapped",
                 r"(col0 [^;]*wdata_padded)\[3:0\]", r"\1[7:4]"),
                ("read data columns swapped",
                 r"(bank\d_rdata)\[7:0\]", r"{\1[3:0], \1[7:4]}"),
                ("write goes to every bank", r" && w?addr\[4:3\] == \d", ""),
                ("two banks mixed up", r"bank1_rdata\[7:0\]", "bank2_rdata[7:0]"),
            ]
            if ports == "1rw":
                bugs.append(("write with en low", r"\.en\(en", ".en((en || we)"))
            for name, find, put in bugs:
                with self.subTest(ports=ports, bug=name):
                    broken, count = re.subn(find, put, wrapper)
                    self.assertGreater(count, 0, "the bug was not planted")
                    self.assertIn("FAIL", simulate(spec, best, broken, model))
            if ports == "1r1w":  # the rule for a read and a write of one address
                broken = model.replace("mem[raddr]", "(we && waddr == raddr) ? wdata : mem[raddr]")
                self.assertNotEqual(broken, model)
                self.assertIn("FAIL", simulate(spec, best, wrapper, broken))


if __name__ == "__main__":
    unittest.main()
