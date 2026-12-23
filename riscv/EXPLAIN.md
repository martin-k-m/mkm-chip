# The RV32I core, explained

This was built with Claude Code. It has run in simulation and synthesis only. No FPGA, no chip.

## What it does

A processor repeats one job: read an instruction, do it, go to the next. This one splits the job in five stages, so five instructions are in progress at once, like cars on an assembly line.

| Stage | Work | Where in `rtl/rv32_core.v` |
|---|---|---|
| IF | read the instruction at `pc` | `---- IF` |
| ID | decode it, read two registers | `---- ID`, `rv32_decode.v`, `rv32_regfile.v` |
| EX | compute, compare, pick the jump target, find traps | `---- EX`, `rv32_alu.v`, `rv32_csr.v` |
| MEM | load or store | `---- MEM` |
| WB | write the result to its register | `---- WB` |

In the best case one instruction finishes every clock. Three things get in the way.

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

No wire can fix this. `stall` holds the `add` in ID for one clock and sends an empty slot down the pipeline. One clock later the loaded value is in WB, and normal forwarding does the rest.

The stall checks if the instruction really reads the register. `lui` has bits in the place where `rs1` would be, but they are part of a number. Waiting for them would be correct and slow.

## Problem 3: the wrong instructions were fetched

A branch is decided in EX. By then two more instructions were fetched from the addresses after it. If the branch is taken, they are wrong. `redirect` marks both as invalid, so they change nothing. A taken branch or a jump costs two clocks. There is no branch prediction.

`FENCE.I` uses the same mechanism. A program that has just written new code runs it, and the two old instructions already fetched must go.

## Traps

An illegal instruction, `ecall`, `ebreak`, a misaligned load or store and a misaligned jump all trap. The core saves the address in `mepc` and the reason in `mcause` and `mtval`, then jumps to the handler in `mtvec`. `mret` goes back.

All of these are found in EX. Memory never reports an error here, so an instruction that has left EX always finishes. That makes traps simple: everything older completes, the trapping instruction and everything younger do nothing. CSRs are read and written in EX too, so they need no forwarding of their own.

The core does not do misaligned loads in hardware. `sw/misaligned.S` is a trap handler that does them one byte at a time. The official test `ma_data` passes because of it.

## How it is checked

**1. The official tests.** 43 small programs, one per instruction or group. Each ends by writing a pass or fail code to a fixed address, `tohost`.

**2. Comparison with Spike.** Spike is the RISC-V reference simulator. `tools/randprog.py` writes a random program, and it runs on both. Both write a list: address, instruction, register written, value, memory address, data. The lists must be equal line by line. The comparison happens after both runs, not clock by clock, because Spike has no pipeline and no clock.

The random programs use nine registers and like to read the ones written last, so hazards are everywhere. They also trap on purpose, jump to addresses that were just loaded, and overwrite their own code.

**3. The timing rule.** Values can all be right in a slow processor. So each gap between two finished instructions must be exactly 1 clock, plus 1 for a load-use wait, plus 2 for a flush. The rule is computed from the list of instructions, not from signals in the core.

**4. Coverage.** `tb/coverage.v` counts how often each case happened: every forwarding source with every kind of user, each reason to stall, each reason to flush, each branch both ways, each load and store in each byte position. A count of zero means the test never tried it, and the run fails.

The first run showed two zeros: a return address (from `jal`) forwarded from MEM or WB. That was not a weak test. It cannot happen: a jump leaves two empty slots behind it, so the first instruction at the target is always three places behind and uses the bypass. The two counters became a "must never happen" check, and a new counter covers the bypass.

**5. Planted bugs.** `tools/mutants.py` breaks the core in 24 ways, one at a time, and records which checks notice.

## Weak points

- Memory answers in the same clock. Real memory and caches do not. There is no way to wait for slow memory, so this core cannot be connected to one as it is.
- No interrupts, no multiply (M), no compressed instructions (C), no user mode, no counters such as `mcycle`.
- `WFI` does nothing, which the spec allows. It is not compared with Spike, because Spike waits there for an interrupt.
- The CSRs are only checked as far as the random programs read them. `misa`, the id registers and odd values in `mstatus` are not covered.
- The coverage list, the random generator and the planted bugs have the same author as the core. The official tests and Spike do not.
- Random testing is not proof. There is no formal check of this core.
- No timing analysis was run, so the clock speed is unknown. The path from forwarding through the adder to the pc is probably the longest.
