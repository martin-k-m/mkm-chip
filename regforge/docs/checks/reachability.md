# Check 2: reachability

Built with Claude Code. Code: the `_case` wires from `regforge/formal.py`, run by `scripts/formal.py`.

## What it checks

"If a write happens, then the value is stored" is true in a block where no write can ever
happen. Such a proof is **vacuous**: green and empty. So each property has a **case**, a
situation where it has something real to check. The solver must find a way to get there. Examples:

| Case | What must be possible |
|---|---|
| `write_<reg>` | a write that really changes a bit |
| `hold_<reg>` | a write happens, and a bit that must not change would look different if it did |
| `set_<reg>` | event and clear on one bit in one clock |
| `clear_<reg>` | a bit was 1, is cleared, and has no event |
| `reset_<reg>` | a reset arrives while the register does not have its reset value |
| `ones_<reg>`, `zeros_<reg>` | all stored bits are 1 at once, then all 0 one clock later |

`ones` and `zeros` have no proof next to them. They ask if the register can take these values at all.

## Run it

`make formal` does both checks. The last column is this one: `reached` or `NEVER`.

## How it works

The solver looks for a sequence of 8 clocks that starts with reset and ends in the case
(`sat -seq 8`). Here the master **must** follow the APB rules: SETUP before ACCESS,
signals held between them, strobes 0 on reads. A case that only a broken master can cause would
prove little.

The search is bounded. `NEVER` means "not within 8 clocks". That is enough for this block:
its longest case needs only a few transfers.

## What a planted bug does

`make formal-bugs` tries two:

1. **In the block:** an event input is not connected. `ones_status` and `zeros_status` are never reached.
2. **In a property:** the condition for `read_load` gets an extra `&& !psel`, so it is never
   true. The proof still says `proved`. Only `read_load` in this check says `NEVER`.

## What it assumes

- The same as the proof: 0 and 1 only, one step per clock, reset first.
- A master that follows the rules, written down in the wire `legal`. If `legal` were too strict,
  cases would go missing and the check would fail. If it were too loose, it could count a case
  that a real master never causes.

## What it does not show

- That the property is right. It only shows that it is not empty.
- That the testbench goes there. That is [coverage](coverage.md).
- Every way to get there. One is enough.

## Interview questions

**What is a vacuous proof?**
A proof of "if A then B" where A never happens. It passes for any B, also a wrong one. Common causes
are a mistake in A, or assumptions that exclude everything.

**How do you find one?**
Ask the solver for a trace where A happens (a cover property in SystemVerilog). Then plant a bug that the
property should see. If the proof still passes, the property is not doing its job.

**Why are assumptions dangerous in formal?**
Each one removes behaviour from the proof. Two that contradict each other remove all of it, and then
everything is proved. Here the proofs assume only a reset at the start. The master rules
are used only in this search, where being too strict shows up as a failure.
