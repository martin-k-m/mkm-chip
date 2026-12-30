# The RV32I core, explained

This was built with Claude Code. It has run in simulation, synthesis and place and route only. No FPGA, no chip.

## What it does

A processor repeats one job: read an instruction, do it, go to the next. This one splits the job in five stages, so five instructions are in progress at once, like cars on an assembly line.

| Stage | Work | Where in `rtl/rv32_core.v` |
|---|---|---|
| IF | send `pc` to the instruction memory | `---- IF` |
| ID | the instruction arrives: decode it, read two registers | `---- ID`, `rv32_decode.v`, `rv32_regfile.v` |
| EX | compute, compare, pick the jump target, find traps | `---- EX`, `rv32_alu.v`, `rv32_csr.v` |
| MEM | send the address of a load or store | `---- MEM` |
| WB | the loaded value arrives: write the result to its register | `---- WB` |

In the best case one instruction finishes every clock. Four things get in the way.

## Problem 1: the value is not written yet

```
add x2, x1, x1
sub x3, x2, x1     # needs x2, but add writes it two clocks later
```

The value already exists: it sits in the MEM stage. **Forwarding** takes it from there. The signals `fwd_mem_rs1` and `fwd_wb_rs1` compare the register an instruction in EX reads with the register an older instruction in MEM or WB will write.

- If both match, MEM wins. It holds the newer instruction.
- `x0` is never forwarded. It is always 0, even if an instruction "wrote" 5 to it.
- An instruction three places behind reads the register file in the same clock as the write. `rv32_regfile.v` passes the new value straight through (the bypass).

## Problem 2: the value does not exist yet

```
lw  x4, 0(x10)
add x5, x4, x2     # the memory has not answered yet
```

No wire can fix this. `stall` holds the `add` in ID for one clock and sends an empty slot down the pipeline. One clock later the loaded value arrives in WB, and normal forwarding does the rest.

The stall checks if the instruction really reads the register. `lui` has bits in the place where `rs1` would be, but they are part of a number. Waiting for them would be correct and slow.

## Problem 3: the wrong instructions were fetched

A branch is decided in EX. By then two more instructions were fetched. So IF has to guess where to go next.

The guess comes from a **branch target buffer**: 16 entries, picked by 4 bits of `pc`. Each holds the rest of `pc` (the tag), the address the jump went to, and a **2-bit counter**. On a match with a counter of 2 or 3, IF goes to the stored address. Otherwise it goes to `pc + 4`.

EX knows the truth. It compares the next address that was guessed with the real one. If they differ, `redirect` marks both younger instructions as invalid, so they change nothing. A wrong guess costs two clocks. A right guess costs nothing.

Why two bits and not one? A loop branch is taken many times and not taken once, at the exit. With one bit that costs two wrong guesses each time round: at the exit, and at the next entry. With two bits the counter goes from 3 to 2 at the exit and still says "taken".

Only instructions that reach EX train the table, so a flush never has to undo anything. A program can overwrite a jump with another instruction. Then the table holds an entry for something that is no jump. The address compare catches it, and the entry is dropped.

`FENCE.I`, traps and `mret` flush the same way and are not predicted.

## Problem 4: the memory is not ready

Block RAM answers in the next clock, and the pipeline is built for that. Other memory can take longer, or refuse a request for a while. `freeze` then holds ID, EX, MEM and WB until the data memory is done. A late instruction only leaves ID empty. [SOC.md](SOC.md) has the details.

## Traps

An illegal instruction, `ecall`, `ebreak`, a misaligned load or store, a misaligned jump and an address without memory all trap. The core saves the address in `mepc` and the reason in `mcause` and `mtval`, then jumps to the handler in `mtvec`. `mret` goes back.

All of these are found in EX. Data requests go out one stage later, in MEM. Memory never reports an error here, so an instruction that has left EX always finishes. The core itself knows which addresses exist and checks them in EX. An error signal from the memory would come two stages later, when a younger instruction may already have changed a CSR. That makes traps simple: everything older completes, the trapping instruction and everything younger do nothing. CSRs are read and written in EX too, so they need no forwarding of their own.

Two moments are easy to get wrong. The first: an instruction traps while the one behind it stalls for its value. The trap must win. The second: an instruction traps while an older load still waits for the memory. `ex_go` holds the trap back until the wait is over, so its state is saved once. Saved twice, the second time would store "interrupts were off" in `mstatus.MPIE`, and `mret` would not switch them on again.

`mcycle` counts clocks and `minstret` counts instructions that finish. Both are read and written in EX like the other CSRs. An instruction in EX that does not trap will finish, so `minstret` can count it there, and the next instruction reads the right number.

## The interrupt

With `IRQ = 1` a device can interrupt the program. The line `irq` goes up and stays up until the program has dealt with the cause. The core takes the interrupt if three bits are 1: the line, `mstatus.MIE` and `mie.MEIE`.

It uses the way of the traps. The question is only which instruction it stops at. The answer is the one in EX, because EX is the point of no return. That instruction has not written a register, a CSR or the memory yet. So it can be thrown away and run again later. `mepc` gets its address, and the two younger instructions are flushed as after a jump. The ones in MEM and WB are older and complete. They may have a store on its way, and a store must not happen twice.

Four moments are easy to get wrong:

- **The pipeline waits for memory.** `ex_go` holds the interrupt back, as it does for traps. Else the state would be saved twice.
- **The instruction in EX would trap too.** The interrupt wins. The instruction runs again after the handler and traps then.
- **The instruction before it switches interrupts off.** It must work at once. `csrci mstatus, 8` protects the next instruction already. So the core looks at the three bits in the clock in which it decides, and not at a copy that is one clock old.

- **The instruction in EX is an `mret`.** The interrupt wins here too. But the program had put its own address into `mepc`, and the interrupt writes over it. So a program must not use `mret` as a jump while interrupts are on, unless the handler helps. In a normal handler they are off. `sw/irq.S` does it with help from its handler, to test the moment.

The core does those with two extra terms: one in `trap`, and one that holds back a write to a counter or to `mie`. Everything else, like dropping a store, is what a trap did before.

How is it checked? The program must not notice. `make irq` runs a program once for every clock, with the interrupt in that clock, takes the handler out of the list of finished instructions, and compares the rest with the run without an interrupt. See the [README](README.md#interrupts).

## Misaligned loads

The core does not do misaligned loads in hardware. `sw/misaligned.S` is a trap handler that does them one byte at a time. The official test `ma_data` passes because of it.

## How it is checked

**1. The official tests.** 43 small programs, one per instruction or group. Each ends by writing a pass or fail code to a fixed address, `tohost`.

**2. Comparison with Spike.** Spike is the RISC-V reference simulator. `tools/randprog.py` writes a random program, and it runs on both. Both write a list: address, instruction, register written, value, memory address, data. The lists must be equal line by line. The comparison happens after both runs, not clock by clock, because Spike has no pipeline and no clock.

The random programs use nine registers and like to read the ones written last, so hazards are everywhere. They also trap on purpose, jump to addresses that were just loaded, call functions, and overwrite their own code, branches included.

It then runs a second time with random waits on both memory ports. The values must still match.

**3. The timing model.** Values can all be right in a slow processor. So `tools/rv.py` holds a second copy of the predictor, written in Python. It reads the list of finished instructions, decides each branch from the register values, and says on which clock each instruction must finish: 1 after the one before, plus 1 for a load-use wait, plus 2 for a flush. Without waits, the core must match every clock. It does not look at signals inside the core.

**4. Coverage.** `tb/coverage.v` counts how often each case happened: every forwarding source with every kind of user, each reason to stall, each reason to flush, each branch both ways, each load and store in each byte position. A count of zero means the test never tried it, and the run fails.

Before the predictor, a return address (from `jal`) could never be forwarded: a jump left two empty slots behind it. With a right guess there are none, so MEM and WB must forward the return address too. Coverage counts both.

**5. Planted bugs.** `tools/mutants.py` breaks the core in 50 ways, one at a time, and records which checks notice.

**6. A bounded formal check.** Random programs only find what they happen to try. riscv-formal turns the core into logic and asks a solver for any program that breaks a rule. Example: `reg` picks one register and one instruction, remembers the last value written to that register, and compares it with the value the instruction used in EX. If forwarding or the stall is wrong, the solver can build a program that shows it. Take away the load-use stall and it needs only two instructions, a load and its user.

The solver looks at a fixed number of clocks after the reset. The pipeline is five stages deep and every planted bug that is caught shows by clock 12, so 15 clocks with waits, or 25 with block RAM timing, leave some room. But that is an argument, not a proof. The tables and the gaps are in the [README](README.md#bounded-formal-check).

**7. Traps and CSRs.** The official machine-mode tests, directed tests, and formal rules of our own in `formal/traps.sv`. The rules keep a second copy of the CSRs. It is updated from the list of finished instructions only, one at a time, as if there were no pipeline. When an instruction reads a CSR, the value must be the one in the copy. The list of CSRs that must exist is written from the specification, not from the core. The first version was a copy of the core's list, and so it could not see that required registers were missing. So a trap saved at the wrong moment shows, whatever the pipeline was doing. See the [README](README.md#traps-and-csrs).

## Weak points

- One request at a time on each memory port. That is enough for block RAM, but it wastes time on memory with a long delay.
- One interrupt line, no timer. No multiply (M), no compressed instructions (C), no user mode, no memory protection.
- The memory map is fixed when the core is built. A device cannot report an error.
- The memory must be reset together with the core.
- `WFI` does nothing, which the spec allows. It is not compared with Spike, because Spike waits there for an interrupt.
- The formal rules for traps and CSRs and the directed tests have the same author as the core. The specification allows some choices, for example what `mtval` holds. The rules check the choice made here.
- The coverage list, the random generator and the planted bugs have the same author as the core. The official tests and Spike do not.
- Random testing is not proof. The formal checks are bounded to the first clocks after a reset.
- The clock speed is a tool estimate, 12.4 MHz on an iCE40 UP5K (12.03 for the slowest of 10 seeds, 12 needed; Ubuntu's older tools say 11.7, too slow). See [SOC.md](SOC.md).
