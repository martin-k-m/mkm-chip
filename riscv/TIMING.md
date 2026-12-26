# The slowest path of the core

[SOC.md](SOC.md#clock-speed) says how fast the core is. This page takes one path apart and shows why it is not faster.

**Built with Claude Code (Opus 5.6). Every delay here is an estimate by nextpnr. No chip was measured.**

```sh
pip install -r fpga/requirements.txt       # yosys and nextpnr, in a virtual environment
make sta                                   # about a minute and a half in CI
make sta PERIOD=70                         # a faster clock, in ns. FREQ=14 takes MHz
make sta REPORT=fpga/sta_seed1.json        # the saved run of this page. Needs only Python
```

It prints every arc of the slowest path with its delay and the running total. If the path is too slow for the clock, it says VIOLATED and make ends with an error, as a build should.

Every number on this page is from seed 1 with Yosys 0.72 and nextpnr 0.11.1, unless it says so. The core sits between registers instead of memories (`fpga/core_pins.v`). CI runs seed 1 again and fails if the path is not the one in `fpga/sta_seed1.json`.

## Setup slack

A register takes its input at a clock edge. The input must be stable a little before that edge: the setup time. So there are two times to compare:

- **Arrival:** when the data gets there. Clock-to-out of the first register, plus every wire and every LUT on the way.
- **Required:** when it has to be there. The clock period minus the setup time of the last register.

**Slack = required - arrival.** Zero or more is fine. Below zero the last register may take a wrong value.

The clock itself also takes time to reach each register, so the general form has more terms:

- arrival = launch clock delay + clock-to-out + wires + LUTs
- required = period + capture clock delay - setup - clock uncertainty

The difference between the two clock delays is the clock skew. **This report has no skew term and no uncertainty.** nextpnr adds a `clk-skew` arc to a path if the two clock delays differ. This path has none, and `sta.py` refuses a path that has one.

At 12 MHz:

```text
clock period               83.333 ns   12.00 MHz
setup                       1.234 ns   (5,19) I0
required, at the latest    82.099 ns   period - setup
arrival                    73.783 ns
slack                       8.316 ns   MET

shortest period            75.017 ns   13.33 MHz, the same as nextpnr's Fmax
in wires                   51.948 ns   69 %
in cells, with setup       23.069 ns   31 %, 21 LUT or carry steps
```

With `PERIOD=70` the arrival stays 73.783 ns, the required time is 68.766 ns, and the slack is -5.017 ns. nextpnr is always told 12 MHz. That does not matter here: with 5, 14 and 20 MHz it made exactly the same placement and routing for this seed.

## The path

An `lb` is in WB. Right behind it a `beq` in EX compares the loaded value. All of this happens in one clock:

```text
 WB                       EX                                                      IF
+--------------+  +-----------+  +------------+  +------+  +---------+  +----------+  +------------+
| wb_result[0] |->| move byte |->| forward    |->| rs1  |->| jump?   |->| next_pc  |->| copy of    |
| (address)    |  | and sign  |  | into rs2   |  | ==   |  | next_pc |  | == guess?|  | pc[4], a   |
+--------------+  +-----------+  +------------+  | rs2? |  +---------+  | redirect |  | flip-flop  |
                                                 +------+               +----------+  +------------+
 1.39 ns           18.98          25.99           39.49     48.34        62.82         73.78, setup 1.23
```

| Signal in `rtl/rv32_core.v` | Ready at, ns | What happened since the row above | LUTs | Wire, ns |
|---|---|---|---|---|
| `wb_result[0]` | 1.39 | the register gives its value. It is the lowest address bit of the load | | |
| `wb_data[28]` | 18.98 | the byte is moved to the bottom, its sign fills the upper bits | 5 | 12.48 |
| `rs2[28]` | 25.99 | forwarding: does EX read the register that WB writes? | 2 | 5.26 |
| `cmp` | 39.49 | 32 bits are compared with 32 bits | 5 | 8.80 |
| `jump` | 43.86 | is it a branch, and is it taken? | 1 | 3.50 |
| `next_pc[2]` | 48.34 | the target or pc + 4 | 1 | 3.60 |
| `redirect` | 62.82 | `next_pc` against `ex_pred_next`: was the guess right? A trap also counts | 4 | 9.97 |
| `next pc, bit 4` (input of `pc`) | 70.73 | the new pc is chosen | 3 | 5.28 |
| `copy of pc[4]` (made by yosys, not in the source) | 73.78 | the wire to the last flip-flop | | 3.06 |

Some of these nets carry the opposite value, for example "not equal". That is the same step.

**What is the last register?** Not a block RAM. It is a flip-flop (`SB_DFF`) in a logic cell, and the 1.23 ns are the setup time of that cell. The source has no such register: it reads the predictor with `pc`, without a clock. A block RAM needs its address before the edge. So yosys also feeds the next `pc` to the memories, at the same edge that writes it into `pc`. `pc` itself is still there and still drives `imem_addr`. The tags and targets went into block RAMs, and this net drives the address pins of four of them. The 2-bit counters `btb_ctr` stayed in flip-flops. To read those, yosys made a copy of address bits, and the copy of bit 4 is the end of this path. It selects the counter only. The `btb_valid` bits are also in flip-flops, but they are selected with `pc[4]` itself. `RADDR` in the name in the report is the name of the net, not of the register.

**How the names were found.** The mapped netlist has names like `..._SB_LUT4_I3_O`. The report prints which registers come in at each step; that part you can run. To be sure, a script gave the registers random values, worked out the netlist, and compared each net of the path with the signals of the Verilog. It used 250 random states, all with a branch, a jump or a plain instruction in EX and both operands forwarded. That script was run once and is not in this repository.

Four names in the report are not the ones in the source: `csr.trap_pc` is `ex_pc`, `dmem_addr` is `mem_result`, `regfile.wa` is `wb_rd`, and `imem_addr` is `pc`. `feed` is the register that stands in for the memories, here `dmem_rdata`.

## Why this one

Three questions wait for each other: what was loaded, is the branch taken, was the guess right. Only then is the next fetch address known, and the predictor needs that address before the clock edge. Forwarding from WB puts the load in front of all this in the same clock.

**69 % of the time is wire.** A LUT costs 0.87 to 1.28 ns, a wire 1.76 to 3.60 ns. So each LUT step costs mostly the trip to the next LUT.

The other seeds (`fpga/timing.json`, seeds 1 to 10, core alone) go from 12.48 to 13.64 MHz, with 69 to 73 % wire. All ten go through forwarding and the branch comparison. The end differs: in eight it is a counter of the predictor, because a jump to a misaligned address must not train it. That is the only bad target that traps in EX. A jump to an aligned address without RAM does train the predictor, and the trap comes later, from the fetch.

## Two ways to make it shorter

**1. Do not forward a loaded value straight into EX** (`LOAD_USE = 2`, already in the source, switched off). The byte move and the sign, 17.59 ns here, leave this path. But then another path is the slowest, so the gain is much smaller. Median of 10 seeds: 13.9 instead of 13.3 MHz. Cost: an instruction right behind its load waits two clocks, not one. The test program `list` needs 14,122 clocks instead of 11,562. Three of the six programs do not get slower in clocks. [SOC.md](SOC.md#the-next-step-measured-but-not-switched-on) has the table.

**2. Put a register behind `redirect`, and also train the predictor one clock later.** This was not built. A rough estimate: if the placement stayed as it is, the part up to `redirect` would need about 65.8 ns: 62.82, one wire of 1.76 and a setup of 1.23. That is about 15.2 MHz. It is not a limit in either direction: a new placement can make this part faster, and another path can be slower. Both changes are needed, because in eight of ten seeds the path ends at the training. Cost: a wrong guess loses 3 clocks, not 2. In the program of `make demo` flushes are 10.8 % of the clocks without waits, so about 5.4 % more clocks. It also needs registers for the new pc and for the training, and one more instruction must be cancelled after a wrong guess.

## What this is not

- **No useful hold check.** Hold asks the opposite question: can new data arrive too early, right after the edge? nextpnr 0.11.1 does look for hold violations, and it printed none here. That says little. For the iCE40 it uses a hold time of 0 for every register, and one delay per wire and cell where a hold check needs the smallest. So there is no hold slack in this report.
- **No I/O timing.** nextpnr reports the longest path from and to the pins, 4.38 and 3.80 ns here, but without a limit. It refuses `set_input_delay` and `set_output_delay` ("Unsupported SDC command").
- **One corner.** nextpnr has one set of delays for the UP5K, and no option for voltage, temperature or speed grade. A chip flow checks slow and fast corners.
- **No clock uncertainty.** `set_clock_uncertainty` is refused too. Jitter would have to come out of the slack. There is no skew term either, see above.
- **Only paths between registers, and only the slowest one.**
- **False paths count too.** nextpnr cannot tell a path that can never happen in a real program from one that can. It reports both.
- **Only an estimate.** The small computer has another slowest path and is slower: 12.4 MHz, see [SOC.md](SOC.md#clock-speed).

## How the report is checked

- The arcs must give nextpnr's total delay and nextpnr's share of wire. Otherwise `make sta` stops with FAIL. The total is compared twice, with Fmax and with the smallest slack in the log, but that is one number in two forms. Single arcs are not checked against anything else.
- `make sta-check` tests the arithmetic with a small path worked out by hand and with the saved path. Nine wrong versions of the sum and eight damaged paths must be refused.
- It also compares this page with the saved path and `fpga/timing.json`: the delays in the table, the diagram and the summary, and some in the text. 16 planted mistakes in the page must be found. The other numbers in the text, such as the clock counts of the programs, and the words are not checked.

## Try to write it yourself

The heart of it is one function, `time_path` in `tools/sta_sum.py`. Delete its body, keep the `def` line and the text in quotes under it, and write it again:

```sh
make sta-check                                       # fails until it is right. Needs only Python
make sta REPORT=fpga/sta_seed1.json PERIOD=70        # your sums in the report: slack -5.017 ns
```

## Interview questions

**1. What is setup slack?** Required time minus arrival time. Required is the period minus the setup time of the last register. With real clocks, add the capture clock delay and take off the uncertainty, and count the launch clock delay in the arrival.

**2. The slack is negative. What can you do?** Run a slower clock, or make the path shorter: fewer LUTs, shorter wires, or a register in the middle. The register costs clocks somewhere else.

**3. Would a slower clock fix a hold violation?** No. Hold compares two things at the same edge, so the period is not in it. The usual fix is more delay in the short path.

**4. Why is most of the delay wire?** Each LUT here takes about 1 ns, and the signal then has to travel to the next one through programmable switches. Placement decides how far, so another seed gives another Fmax.

**5. How do you know your report is right?** The total and the share of wire must agree with what nextpnr prints itself. Damaged paths are refused, and that is tested. It does not prove that nextpnr's delays are right.

**6. Your path ends in a register that is not in your source. Why?** yosys made it. Block RAM needs the address before the edge, so yosys also feeds the next `pc` to the predictor's memories. `pc` itself is still there. This flip-flop is a copy of `pc[4]`. It selects the counter, which is not in block RAM.
