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


def done(pc=CODE, insn=0x13, trap=False, rd=0, value=0, cycle=0):
    return rv.Step(cycle, pc, insn, trap, rd, value, False, 0, None, None)


HANDLER = CODE + 0x80
ADD, JAL, LOAD = 0x002081b3, 0x0080006f, 0x0000a183


class Signature(unittest.TestCase):
    def sign(self, steps, ref):
        return shrink.signature(rv.compare(steps, ref) or "no end", steps, ref, HANDLER)[:2]

    def test_a_wrong_register(self):
        self.assertEqual(self.sign([done(insn=ADD, rd=3, value=1)], [rv.RefStep(CODE, ADD, 3, 2, None, None)]),
                         ("register", "alu"))

    def test_a_wrong_pc_is_blamed_on_the_instruction_before(self):
        self.assertEqual(self.sign([done(insn=JAL), done(pc=CODE + 4)], [step(insn=JAL), step(pc=CODE + 8)]),
                         ("pc", "jump"))

    def test_a_trap_too_many_and_a_trap_too_few(self):
        self.assertEqual(self.sign([done(insn=LOAD, trap=True), done(pc=HANDLER)], [step(insn=LOAD)]),
                         ("trap", "load"))
        self.assertEqual(self.sign([done(insn=JAL), done(insn=LOAD, pc=CODE + 8)],
                                   [step(insn=JAL), step(pc=HANDLER)]), ("no trap", "load"))

    def test_late_and_early(self):
        for cycle, what in ((3, "late"), (0, "early")):
            steps = [done(insn=ADD), done(pc=CODE + 4, insn=LOAD, cycle=cycle)]
            self.assertEqual(shrink.signature("", steps, [], None, {})[:2], (what, ("alu", "load")))

    def test_numbers_do_not_count(self):
        signs = {shrink.signature(f"memory access {n}: the memory saw it", [], [], HANDLER) for n in (1, 2)}
        self.assertEqual(len(signs), 1)

    def test_a_cut_that_changes_the_signature_is_refused(self):
        case = shrink.Case(3)

        def run(sim, keep, modes):                # the wanted bug needs line 5, another one shows without it
            return modes[0], shrink.Failure("", ("pc", "jump", 0) if case.items[5] in keep else ("register", "alu", 0))
        with mock.patch.object(case, "run", run):
            self.assertEqual(case.shrink("sim", "values", ("pc", "jump", 0), "class")[0], [case.items[5]])
            self.assertEqual(case.shrink("sim", "values", ("pc", "jump", 0), "kind")[0], [])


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
