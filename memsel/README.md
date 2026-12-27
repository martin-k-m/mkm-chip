# memsel: pick a memory macro

**Every macro here is made up.** The names, sizes, areas and times in [macros.toml](macros.toml) were invented for this exercise. They do not come from a foundry, a memory compiler or a datasheet. Everything here ran in simulation only.

Built with Claude Code.

## What it does

A chip stores bits in flip-flops or in SRAM. An SRAM macro is a ready-made block of memory with a fixed number of words, bits and ports. For a large memory it takes much less area than flip-flops.

A design rarely needs exactly the size that a macro has. So a flow builds the memory from several macros:

- **Wider:** put macros side by side. Each one stores some of the bits of a word. These are the columns.
- **Deeper:** stack macros. Each row, or bank, stores some of the words. A read mux then picks the right bank. Each time the number of rows doubles, the mux gets one more level and the read takes longer. A small macro can still win on time, because it is faster itself: in the table below, 4 rows of 256 words beat 2 rows of 512.

There are many ways to do this, and each has its own area and speed. `memsel` tries every macro in the list, drops those with the wrong ports or a read that is too slow, and takes the smallest area. On a tie it takes the faster one, then the one with fewer macros, then the first name in the alphabet.

## Run it

Needs `make`, Python 3.12 or newer and, for the tests, `iverilog` and `yosys`. Ubuntu 24.04: `sudo apt install make python3 iverilog yosys`. Mac: `brew install python icarus-verilog yosys` (the `python3` that comes with macOS is too old). Some command blocks have `#` comments. In zsh, the Mac's shell, run `setopt interactivecomments` first, or leave the comments off. From the top folder of the repository:

```sh
make -C memsel demo   # one report, and the Verilog in memsel/build/
make -C memsel test   # all tests
```

For another memory, in `memsel/`: `python3 memsel.py --depth 300 --width 20 --ports 1r1w --max-ns 0.8 --out build`

`1rw` is one port that reads or writes in each clock cycle. `1r1w` is a read port and a write port that work in the same cycle.

**Limits of the inputs.** The memory, and each macro in the list, has 1 to 65536 words of 1 to 1024 bits. A macro's depth must also be a power of two, 2 or more. `--max-ns` is from 0.001 (1 ps) to 1000. Anything finer than 1 ps is cut off. Input outside these limits is refused with an error (exit code 2). If no macro fits, the exit code is 1.

## A worked example

`make -C memsel demo` asks for 1000 words of 40 bits, one port, and a read in at most 0.75 ns:

```
MADE-UP MACROS: not from a foundry or a memory compiler. Do not use for a chip.
Need: 1000 words x 40 bits, 1rw, at most 0.750 ns

macro              rows x cols    area      ns  wasted bits  result
fake_1rw_256x16          4 x 3    9000   0.660         9152  rejected: larger area
fake_1rw_256x32          4 x 2    9800   0.680        25536  rejected: larger area
fake_1rw_512x32          2 x 2    8680   0.730        25536  CHOSEN: smallest area that fits
fake_1rw_1024x16         1 x 3    7080   0.800         9152  rejected: too slow
fake_1rw_1024x32         1 x 2    8140   0.850        25536  rejected: too slow
fake_1r1w_128x16         8 x 3   17280   0.720         9152  rejected: wrong ports
fake_1r1w_256x32         4 x 2   14800   0.720        25536  rejected: wrong ports
fake_1r1w_512x32         2 x 2   13040   0.780        25536  rejected: wrong ports, too slow
```

How to check the chosen line by hand:

- 1000 words need 2 rows of 512. 40 bits need 2 columns of 32.
- Area: 4 macros of 2170 is 8680. The area of the mux is not counted.
- Time: 650 ps for the macro and 80 ps for one mux level is 730 ps. Three or four rows would need two levels.
- Wasted bits: 4 x 512 x 32 is 65536 bits, and 1000 x 40 is 40000. The rest, 25536, is never used.

`fake_1rw_1024x16` would be smaller, but it needs 0.8 ns. With `--max-ns 0.8` it wins, because the limit itself is allowed.

## The Verilog

The demo writes two files. `mem_1000x40_1rw.v` is the wrapper: it connects the macros. `fake_1rw_512x32_sim.v` is a model of the macro, for simulation only.

- **Reads take one clock.** The data comes after the clock edge that takes the address. It stays the same until the next read. That is a rule of these made-up models. A real macro may do something else, so read its datasheet.
- **The bank number must wait too.** The data comes one clock after the address. By then the address may point to another bank. So the wrapper stores the bank number in a register, `read_bank`, at each read. Without that register, the mux picks the wrong bank.
- **The read mux is a tree.** Each level uses one bit of the bank number and halves the number of words left. So 64 banks need 6 levels, not a chain of 64.
- **Read and write of one address in the same cycle (`1r1w`):** the read gives the old word. The new word is there from the next cycle. This is a rule of these models. For a real macro, read its datasheet.
- **Addresses at or above the depth:** do not use them. Nothing checks them. If the macros have spare words there, they work like normal words. If there is no bank there, a write is lost and a read gives 0. Neither one changes a word below the depth.

The tests simulate the generated Verilog next to one plain array, with random reads and writes, and compare the read data in every cycle. They cover both port types, eight shapes each, and every macro in the list. They also plant bugs in the Verilog, such as a bank number with no register, swapped columns and a write that goes to every bank. The simulation must fail for each one. One more test asks yosys for the longest path, to see that the mux grows like a tree.

## Your part

Open `memsel.py` and delete the body of `tiling`, but keep its first two lines (the `def` and the description). Write it again. It takes the size of the memory and the size of one macro, and returns how many rows and columns are needed.

```sh
make -C memsel test
```

With an empty body the first test fails and shows a call and the answer it should give. When all tests pass, your version is right for every case in the tests.

Then say out loud: why does 257 words need two rows of 256? What changes in the wrapper when `rows` goes from 1 to 2?

## What a real flow does that this does not

- **Timing corners.** A real macro has timing files for several combinations of process, voltage and temperature, with setup and hold times too. Here a macro has one number.
- **Memory compilers.** A flow often uses a tool from the foundry or an IP vendor that generates a macro of the size you ask for. Here the list is fixed.
- **Column mux factor.** The same words and bits can be laid out as a tall or a wide array. That changes speed, area and shape.
- **Power.** Leakage, the energy of each read and write, and sleep modes.
- **Test and repair.** Built-in self-test (BIST), and spare rows or columns that replace broken ones.
- **Layout.** Where the macros go, and the delay of the wires between them. The logic that decodes the bank for each macro has no delay here either.
- **More kinds of memory.** Write masks for single bytes, more ports, two clocks, a mix of macro types in one memory, or plain flip-flops when the memory is small.
