# From a core to a small computer

[README.md](README.md) is about the processor core. This page is about what had to change so that it can run on an FPGA: real block RAM, a serial port, and a clock speed.

**Built with Claude Code (Opus 5.6). It has never run on an FPGA. The clock speed is an estimate by nextpnr, not a measurement.** What was run: simulation of the Verilog, simulation of the netlist that yosys made for the chip, and place and route.

## What was built

| Part | File |
|---|---|
| Core with a request/ready handshake on both memory ports | `rtl/rv32_core.v` |
| Small computer: core, 4 KiB of block RAM, serial port, two LEDs | `fpga/soc.v` |
| The program it runs: prints a greeting and some primes, then echoes in upper case | `sw/soc/hello.c` |
| Pins of the iCEBreaker board (iCE40 UP5K, sg48) | `fpga/icebreaker.pcf` |
| Testbench that sees only the pins and decodes the serial line | `tb/tb_soc.v` |
| Simulation, planted bugs, synthesis, timing | `tools/soc.py` |

The serial port uses `../rtl/uart_tx.v` and `../rtl/uart_rx.v` unchanged.

## The memory problem

The first version of the core read memory in the same clock. Block RAM cannot do that. It takes the address at a clock edge and shows the data after that edge.

So the address now goes out one stage earlier than the data is used:

| Port | Address goes out in | Answer is used in |
|---|---|---|
| instructions | IF | ID |
| data | MEM | WB |

With block RAM this costs no clocks. The CPI of the six test programs is the same as before, to the clock: 1.00 to 1.27. The price is a longer path: a loaded value now arrives in WB and must still reach EX in the same clock.

The branch predictor did not have to change. It reads its table with the pc, in the clock in which the address goes out. It never looks at the instruction, so it does not have to wait for the memory. The guess travels with the fetch and is compared in EX, as before.

### The handshake

- `req` and `ready` both 1 at a clock edge: the memory took the request.
- `rvalid`: the answer to a read is there, in this clock only.
- One unanswered read per port. A new request may go out in the clock of the answer.
- A write is done when it is taken. It gets no answer.

Block RAM is always ready and answers in the next clock. The serial port is not: a store to it waits while the sender is busy. So the wait logic is really used, also in the netlist.

### Four things that can go wrong

1. **A jump while a fetch is on its way.** The answer will be a wrong instruction. `if_drop` remembers to throw it away.
2. **ID has to wait when its instruction arrives.** The memory shows it for one clock only. A one-entry buffer (`kept_insn`) holds it.
3. **A loaded value arrives while MEM has to wait.** EX may still need it, so WB keeps it in `wb_result`.
4. **EX repeats its work while the pipeline is frozen.** A trap must save its state once, and a branch must train the predictor once. `ex_go` is 1 only in the clock in which EX finishes.

A trap never has to cancel a load or a store. All traps are found in EX, and data requests go out one stage later, in MEM.

## How it was checked

@CHECKS@

The testbench memory gives unknown values (x) in every clock without `rvalid`. With waits, it refuses requests and delays answers at random, in 10, 30 or 60 % of the cases.

A load that is made twice still gives the right value from RAM, so Spike cannot see it. On a serial port it would lose a byte. So the testbench also writes down every access the data memory took, and each must match one instruction.

### Planted bugs in the handshake

Each row is one bug put in a copy of the core. The numbers say how many of 43 tests or 40 programs noticed.

@BUGS@

@BUGTEXT@

## Clock speed

iCE40 UP5K, nextpnr, 10 seeds each, everything with the branch predictor unless it says so. The board's clock is 12 MHz. A seed is a random start for the placement; the spread shows how much is luck.

@TIMING@

**The critical path before.** A loaded byte leaves the block RAM, is moved into place, is forwarded into EX, and goes through the ALU. Then its low two bits are checked for a misaligned address. If they are bad, that is a trap, and an instruction that traps must not train the branch predictor. So the path ends at the predictor's table. All in one clock.

Part of this path can never matter. For a load the ALU always adds. But the ALU's output also comes from the comparator and the shifter, and the timing tool does not know that they are unused for a load. @SEEDS@

**The one change.** The misaligned check needs only two bits of the address. Now a 2-bit adder of its own computes them (`ALIGN_ADDER = 1`). Same behaviour, no extra clocks.

@CHANGETEXT@

**The critical path now.** It starts in the same place: block RAM, byte into place, forwarding. The names in the report then point to the branch decision and end at the predictor's table or at the pc. Most of the time is wire, not logic.

### The next step, measured but not switched on

`LOAD_USE = 2` sends a loaded value to the register file first, not straight into EX. That cuts off the start of the path. But an instruction right behind its load now waits two clocks, not one.

@LATE@

## Put it on a board later

This was not done. It needs an iCEBreaker and the icestorm tools.

```sh
make setup                               # once, for the RISC-V compiler
pip install -r fpga/requirements.txt     # yosys and nextpnr, in a virtual environment
make timing                              # writes build/soc/pnr-111-1.asc
icepack build/soc/pnr-111-1.asc soc.bin
iceprog soc.bin
```

Then open the USB serial port at 115200 baud and press the reset button. Expected: `Hello from RV32I`, the primes below 60 and a green LED. Things to look at first if it stays quiet: the serial port number, and whether the button pin reads 1 when it is not pressed.

## Interview questions

**1. Why does block RAM change a pipeline?**
It has a register inside. The data comes after the clock edge that took the address. So the address must go out one clock before the data is needed.

**2. Then why did CPI not get worse?**
The register of the block RAM took the place of a pipeline register. The instruction register between IF and ID is now inside the RAM. For loads, the byte shifting moved from MEM to WB.

**3. What happens to a fetch that is on its way when a branch is taken?**
It cannot be called back. The core marks it (`if_drop`) and ignores the answer. If the memory is slow, the new fetch waits until the old answer has come, because only one may be open.

**4. Does the branch predictor have to wait for block RAM too?**
No. It guesses from the pc alone, one clock before the instruction is there. The check comes later, in EX, when the core knows what the instruction was.

**5. What is the difference between `stall` and `freeze`?**
`stall` holds IF and ID and lets the load ahead move on. `freeze` holds ID to WB, because the data memory is not done. A stall sends an empty slot into EX. A freeze moves nothing.

**6. Why freeze everything and not only MEM?**
It is simple. If WB moved on while EX stood still, a value that EX wants to forward would be gone. The price is one signal that reaches hundreds of flip-flops.

**7. Can a trap happen while a load is open?**
Yes, an older load can still be waiting in WB. The trapping instruction sits in EX, and `freeze` holds it there. It traps in the clock in which the load is done. Its own load or store was never sent.

**8. What is setup time?**
The input of a flip-flop must be stable for a short time before the clock edge. Clock-to-output, plus all logic and wires on the path, plus setup must fit in one clock period. The slowest path decides the clock speed.

**9. What is the critical path here, and what did you do about it?**
Block RAM to byte alignment to forwarding to the ALU to the misaligned check to the branch predictor's table. The check waited for the whole ALU, but it needs two bits of a sum. I gave it a 2-bit adder. @Q8@

**10. What does Fmax from nextpnr mean?**
The tool adds up delays from a model of the chip, for this one placement, and gives the clock at which the slowest path just fits. It does not mean that a board ran at that speed. It covers paths between flip-flops, not the timing of the outside pins. It counts paths that can never be used, so it can be too low. Another seed or another tool version gives another number.

**11. Why simulate the netlist?**
To check that synthesis kept the behaviour: the RAM contents, the byte enables, reset, the start values. It has no real delays, so it says nothing about speed. Timing analysis does that part.

**12. Why does reset last 128 clocks?**
On the iCE40, block RAM must not be read in the first microseconds after configuration. Simulation does not show this. 128 clocks at 12 MHz are about 10 microseconds.

**13. Why is the RAM built twice?**
An iCE40 block RAM has one read port. The core reads an instruction and a data word in the same clock. Two copies, written together, give two read ports. 4 KiB costs 16 block RAMs, not 8.

## Limits

- Never on an FPGA. No real serial cable, clock or button was involved.
- The netlist simulation has no delays. The routed design was not simulated.
- The timing covers the slowest clock-to-clock path. No timing was set for the pins; the serial line and the button go through two flip-flops first.
- The reset button does not restore the RAM. The program clears its own table when it starts.
- The address decoder is small: RAM repeats every 4 KiB, and unused addresses do not trap.
- The random waits, the coverage list and the planted bugs have the same author as the core. Spike and riscv-tests do not.
- The timing rule (every clock explained) is only checked without waits. A bug that only wastes clocks while the memory is slow would not be seen, for example a branch that trains the predictor twice.
