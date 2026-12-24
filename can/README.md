# can: a CAN 2.0 frame transmitter and receiver

A node for the CAN bus in Verilog. It sends and receives classic CAN 2.0 frames: standard and extended ids, data and remote frames, 0 to 8 data bytes. It is the first step towards a CAN controller for the [RISC-V core](../riscv/) in this repository.

**It ran in simulation (Icarus Verilog) and in yosys. It was not put on an FPGA or a chip, and it never saw a real CAN bus or a real CAN controller.** Built with Claude Code (Opus 5.6) as a coding assistant.

Most of the work is the checking. Every bit is compared with a second implementation: the C encoder and decoder of [mkm-can](https://github.com/martin-k-m/mkm-can), written earlier for another project. CI fetches it at a pinned commit and does not change it.

## Results

From the CI run of 24 Dec 2026 (UTC), with yosys 0.33. Most vectors run at 16 clocks per bit, a smaller set at 12 and at 25.

| What | Result | Command |
|---|---|---|
| Verilog sends, mkm-can's encoder is the reference | 6,326 random frames, every bit on the bus is the same | `make compare` |
| Verilog receives | 15,513 bit strings, 7,613 of them damaged on purpose. Result, bit position and ACK pulse are right for all | `make compare` |
| of these, judged by mkm-can's strict decoder | 12,530: it says 6,542 good, 3,339 CRC, 2,306 stuff and 343 form errors. The Verilog says the same | `make compare` |
| Two Verilog nodes on one bus, clocks 0.4 % apart | 1,400 frames received and acknowledged | `make compare` |
| Sender's bit time may be off by (steps of 0.25 %, 400 good frames each) | 16 and 25 clocks per bit: -1.50 % to +2.25 %. 12 clocks: -1.00 % to +1.75 % | `make tolerance` |
| Planted bugs | 33 of 34 caught. The other one, a single flip-flop on the bus input, cannot be seen in simulation | `make mutants` |
| Size of the node, yosys iCE40 estimate | 612 LUT4 and 292 flip-flops, no latches | `make synth` |
| of that, each part mapped alone | sender 196 LUT4 and 139 flip-flops, receiver 387 and 146, bit timing 27 and 7 | `make synth` |

The size is a mapping estimate. There was no place and route and no timing analysis.

**Why an outside reference.** 18 of the 33 caught bugs pass when the node only talks to a copy of itself. A wrong CRC polynomial is one of them: both sides are wrong in the same way and agree.

**What the checks found.** The comparison found no bug in the Verilog and none in mkm-can. It did find mistakes in the tests. The first planted-bug run missed two bugs, because no test sent a start bit in the third pause bit and no edge was ever early enough for a partial resync. Both cases are tested now.

## How it works

| File | What |
|---|---|
| `rtl/can_bit_timing.v` | finds where each bit starts and when to read it |
| `rtl/can_crc15.v` | the CRC, one bit at a time |
| `rtl/can_tx.v` | sender: fields, stuff bits, CRC, looks at the ACK slot |
| `rtl/can_rx.v` | receiver: removes stuff bits, checks everything, says when to acknowledge |
| `rtl/can_node.v` | the three together, with two pins for a transceiver |
| `tb/tb_can.v` | plays vectors from a file and logs what happens. It judges nothing |
| `tools/canref.py` | mkm-can through ctypes, and `follow()`, a small decoder in Python |
| `tools/compare.py` | makes the vectors and compares |
| `tools/mutants.py` | plants 34 bugs, one at a time |

**Synchronization.** A CAN frame carries no clock. The receiver counts clocks inside each bit and reads the line once, at three quarters of the bit. A sender's clock is always a little different, so the counter is corrected at each falling edge, because a bit starts there:

- Between frames, a falling edge is a start bit. The counter goes to 0. This is the hard sync.
- Inside a frame, the counter moves towards 0 by at most 1/8 of a bit. This is the resync. One bad edge can then not do much harm.

Bit stuffing makes this work. After five equal bits the sender adds the opposite bit, so a falling edge comes at least every 10 bits.

**Stuff bits.** They cover everything from the start bit to the last CRC bit. A stuff bit counts as the first bit of the next run. If the last CRC bit ends a run of five, one more stuff bit follows. The CRC does not include stuff bits.

**CRC check.** The receiver feeds the received CRC into its own CRC register. If all is right the register ends at 0.

## Where it differs from mkm-can on purpose

mkm-can's decoder is strict. It accepts only what its own encoder can produce. The Verilog follows CAN 2.0 for receivers in four places:

| Case | mkm-can | This receiver |
|---|---|---|
| length code 9 to 15 | form error | 8 data bytes |
| SRR bit dominant | form error | ignored |
| reserved bits r1 and r0 recessive | form error, or read as a CAN FD frame | ignored |
| last end-of-frame bit dominant | form error | the frame is good |

2,983 bit strings have one of these. There the reference is `follow()`. On the 12,530 others `follow()` and mkm-can must agree, and they do.

## Run it

Needs `make`, `gcc`, `git`, `python3`, `iverilog` and `yosys`.

```sh
make deps       # fetch mkm-can at the pinned commit
make compare    # both directions and two nodes
make tolerance  # how far may the bit rates differ?
make mutants    # 34 planted bugs
make synth      # yosys cell counts
```

## Not done

- **No arbitration.** Two nodes must not start at the same time. The sender does not compare the bus with what it sends, so it has no bit errors either. This is the next milestone.
- No error frames, overload frames, error counters, error passive or bus-off. After an error the receiver only reports it and waits for 11 recessive bits.
- No automatic retry. `tx_acked` tells whether somebody acknowledged.
- No registers, buffers, filters or interrupts, and no connection to the RISC-V core. A received frame stays on the outputs until the next start bit.
- The bit timing is simpler than in a real controller. The sample point is fixed. The rules "only one sync per bit" and "only after a recessive sample" are missing, so noise inside a frame could move the counter more than it should. Short pulses were tested only on an idle bus.
- No model of wire delay, transceivers or metastability.
- No CAN FD.
- The two implementations are separate code, but they have the same author and the same kind of AI assistant. A shared wrong idea about CAN would not show. `build()`, which makes the unusual frames, uses mkm-can's CRC. Nothing was compared with a real controller.
