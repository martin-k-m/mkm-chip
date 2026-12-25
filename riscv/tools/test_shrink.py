"""Tests of tools/shrink.py that need no compiler and no simulator.

python3 -m unittest discover -s tools
"""
import unittest
from unittest import mock

import randprog
import rv
import shrink


class Ddmin(unittest.TestCase):
    def test_keeps_only_what_is_needed(self):
        for jobs in (1, 4):
            with self.subTest(jobs=jobs):
                got = shrink.ddmin(list(range(500)), lambda s: {7, 250, 499} <= set(s), jobs)
                self.assertEqual(got, [7, 250, 499])

    def test_order_of_lines_is_kept(self):
        got = shrink.ddmin(list(range(60)), lambda s: 40 in s and 3 in s)
        self.assertEqual(got, [3, 40])

    def test_two_lines_that_must_go_together(self):
        # 10 and 14 can only be removed in one step, like a jump and the address it uses.
        def fails(s):
            return 30 in s and (10 in s) == (14 in s)
        self.assertEqual(shrink.ddmin(list(range(40)), fails), [30])

    def test_a_result_of_no_lines(self):
        self.assertEqual(shrink.ddmin([1, 2, 3], lambda s: True), [])


CODE, TOHOST = rv.BASE, rv.BASE + 0x100
DATA = rv.BASE + 0x200


def step(pc=rv.BASE, insn=0x13, addr=None, data=None):
    return rv.RefStep(pc, insn, 0, 0, addr, data)


END = step(addr=TOHOST, data=1)


class Fair(unittest.TestCase):
    def why(self, *ref):
        return shrink.unfair(list(ref), TOHOST, TOHOST)

    def test_a_program_that_ends(self):
        self.assertIsNone(self.why(step(addr=DATA, data=5), END))

    def test_endless(self):
        self.assertEqual(self.why(step()), "does not finish")
        # A long program that does end gets more clocks, so that it does not look stuck.
        self.assertEqual(shrink.clock_limit([step()] * 700 + [END], TOHOST, 0), 8000)
        self.assertEqual(shrink.clock_limit([step()] * 15000 + [END], TOHOST, 0), 60000)

    def test_outside_ram(self):
        self.assertEqual(self.why(step(pc=0), END), "runs outside RAM")
        self.assertEqual(self.why(step(addr=0x1000), END), "accesses an address outside RAM")
        self.assertEqual(self.why(step(pc=DATA), END), "runs its data as code")

    def test_code_written_without_fence_i(self):
        store = step(addr=CODE + 4, data=0x13)
        self.assertEqual(self.why(store, step(), END), "writes its own code without FENCE.I")
        self.assertIsNone(self.why(store, step(insn=shrink.FENCE_I), END))

    def test_a_stray_store_to_tohost(self):
        self.assertEqual(self.why(step(addr=TOHOST, data=7), END), "stores something else to tohost")


class Kinds(unittest.TestCase):
    def kinds(self, wrong, late=None):
        case = shrink.Case(3)
        with mock.patch("random_compare.judge", return_value=(wrong, late, {}, [])), \
                mock.patch("rv.symbol", return_value=TOHOST):
            return [m for m in shrink.MODES if case.judge("sim", "elf", [], m)]

    def test_a_mismatch_with_spike_is_not_a_monitor_failure(self):
        self.assertEqual(self.kinds("x3 = 1, Spike has x3 = 2"), ["values", "waits"])
        self.assertEqual(self.kinds("must never happen: ['a']"), ["monitor"])

    def test_timing_counts_only_when_the_values_are_right(self):
        self.assertEqual(self.kinds(None, "one clock late"), ["timing"])
        self.assertNotIn("timing", self.kinds("x3 = 1, Spike has x3 = 2", "one clock late"))


class Text(unittest.TestCase):
    def test_all_lines_give_the_program_of_randprog_with_the_fixed_start(self):
        case = shrink.Case(3)
        full = case.text(case.items)
        self.assertEqual(full.replace("\n".join(shrink.START) + "\n", ""), randprog.Program(3).text)

    def test_labels_stay_when_every_instruction_goes(self):
        case = shrink.Case(3)
        text = case.text([])
        for i in case.labels:
            self.assertIn(case.lines[i], text)


if __name__ == "__main__":
    unittest.main()
