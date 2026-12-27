# Check 1: the formal proof

Built with Claude Code. Code: `regforge/formal.py` writes the properties, `scripts/formal.py` runs them.

## What it checks

A simulation tries some inputs. This proof covers every input in every clock, for one
generated APB block. The properties are made in Python from the register map.
They look only at the pins and never read the generated Verilog.

| Property | Rule |
|---|---|
| `reset_<reg>` | while `rst_n` is low, and until the first clock edge after it, every stored field has its reset value |
| `write_<reg>` | after a write, each `rw` bit with its strobe on has the written value |
| `hold_<reg>` | every other `rw` bit keeps its value: other register, strobe off, read, no transfer |
| `set_<reg>` | a hardware event sets its `w1c` bit, also when software clears it in the same clock |
| `clear_<reg>` | writing 1 with the strobe on clears a `w1c` bit |
| `keep_<reg>` | a `w1c` bit with no event and no clear keeps its value |
| `read_<reg>` | a read gives the stored fields and the `ro` inputs, and 0 for bits with no field |
| `unmapped_read` | a read of an address with no register gives 0 |
| `pslverr` | 1 in ACCESS at an address with no register, 0 at all other times |
| `pready` | 1 in ACCESS, so a transfer always ends after one ACCESS clock |
| `quiet` | a clock that is not ACCESS, such as SETUP, changes no `rw` bit and clears no `w1c` bit |

Read only behaviour is covered by `read_<reg>`: it compares with the input pin, also after writes.

## Run it

```sh
make formal          # timer and gpio. About 15 seconds each. Needs only Yosys
make formal-bugs     # 43 broken blocks, each must fail. A few minutes
python3 scripts/formal.py --fuzz 10    # 10 random maps and 10 with awkward names
```

## How the proof works

It is **induction**, with the solver inside Yosys (`sat -tempinduct`):

1. Base case: the property holds in the first clock, with reset active.
2. Step: take **any** state, also one the block can never be in. If the property
   holds in this clock, it holds in the next one.

Together they mean: in every clock, forever. One step is enough here (length 1),
because every stored bit is visible on an output pin and each rule only compares two clocks
that follow each other. So a `proved` result is not bounded to a number of clocks.

## Before the proof

The solver has one step per clock. It does not see edges, and it accepts a signal with two
drivers. So `scripts/formal.py` first looks at the circuit and stops if it finds:

- a flip-flop that is not on the rising edge of `clk`, or a latch
- a signal with two drivers, or with none (`check -assert` in Yosys)

An independent reader found this gap: a block on `negedge clk` was "proved" in the first version.
`tests/test_checks.py` keeps those blocks.

## What a planted bug does

`make formal-bugs` breaks the generated Verilog. The 40 APB bugs of `scripts/mutants.py`
are all caught, and every kind of property is broken by at least one. Three more bugs pass the
generated testbench, with all of its checks:

| Bug | Testbench | Proof |
|---|---|---|
| writing `32'hdeadbeef` to `load` is lost | PASS | broken, with a counterexample |
| the odd address `0x9d` also writes `ctrl` | PASS | broken, with a counterexample |
| `ctrl` is stuck after 5000 writes | PASS | not proved |

The last one matters. A search of 8 clocks from reset finds nothing wrong. Induction
starts from any state, also from "the counter is at 5000", so the step fails. The answer is "not proved",
not "broken": Yosys has no trace from reset.

## What it assumes

- Reset is low in the first clock.
- All signals are 0 or 1, never X. Inputs change once per clock. One clock.
- Yosys reads the Verilog the way other tools do.
- **Nothing about the master.** The rules hold even if it breaks the APB protocol.

## What it does not show

- It proves the blocks of the maps that were run. It does not prove the generator for every map.
- A wrong rule. The same author wrote the rules and the generator.
- Reset pulses shorter than a clock. The model has one step per clock. In it, an active reset acts at once.
- That `clk` is the right clock. The check above only sees that every flip-flop uses it.
- Timing, glitches, setup and hold, clock domain crossing, power up values.
- The simple bus top. Its register block is the same file, and it is proved only through the bridge.
- Full APB compliance. There is no commercial checker behind this.

## Interview questions

**Why induction and not only a search of the first 20 clocks?**
A search from reset (bounded model checking) says nothing about clock 21. Induction says
that no step from a good state leads to a bad one, so it holds in every clock. The bug
after 5000 writes shows the difference.

**A property is true, but the induction step fails. What do you do?**
The step started from a state that the design cannot really reach. Look at that state. Then add a
helper property that rules it out and prove that one too, or use a longer induction. This block
needs neither, because all its state is on its pins.

**Why do the properties compare pins and not the internal signals?**
A property that copies the RTL would copy its bugs. These come from the map and use only the
pins, so the block can be written in another way and the same properties still apply.
