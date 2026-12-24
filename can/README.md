# can: a CAN 2.0 frame transmitter and receiver

A node for the CAN bus in Verilog. It sends and receives classic CAN 2.0 frames: standard and extended ids, data and remote frames, 0 to 8 data bytes. It is the first step towards a CAN controller for the [RISC-V core](../riscv/) in this repository.

**It ran in simulation (Icarus Verilog) and in yosys. It was not put on an FPGA or a chip, and it never saw a real CAN bus or a real CAN controller.** Built with Claude Code (Opus 5.6) as a coding assistant.

Most of the work is the checking. Every bit is compared with a second implementation: the C encoder and decoder of [mkm-can](https://github.com/martin-k-m/mkm-can), written earlier for another project. CI fetches it at a pinned commit and does not change it.

## Results

From the CI run of 24 Dec 2026 (UTC), with yosys 0.33. Most vectors run at 16 clocks per bit, a smaller set at 12 and at 25.

| What | Result | Command |
|---|---|---|
| Verilog sends, mkm-can's encoder is the reference | 6,326 random frames, every bit on the bus is the same | `make compare` |
| Verilog receives | 16,713 bit strings: 7,613 damaged on purpose, 1,200 with dominant bits soon after the frame. Result, bit position and ACK pulse are as expected for all | `make compare` |
| of these, judged by mkm-can's strict decoder | 12,059: it says 7,134 good, 2,276 CRC, 2,306 stuff and 343 form errors. The Verilog says the same | `make compare` |
| Two Verilog nodes on one bus, clocks 0.4 % apart | 1,400 frames received and acknowledged | `make compare` |
| A request to send while another node starts a frame | 700 rounds. In 485 the node received and acknowledged that frame first and then sent its own. In 215 it was first | `make compare` |
| Sender's bit time may be off by (steps of 0.25 %, 400 good frames each) | 16 and 25 clocks per bit: -1.50 % to +2.25 %. 12 clocks: -1.00 % to +1.75 % | `make tolerance` |
| Planted bugs | 37 of 38 caught. The other one, a single flip-flop on the bus input, cannot be seen in simulation | `make mutants` |
| Size of the node, yosys iCE40 estimate | 627 LUT4 and 298 flip-flops, no latches | `make synth` |
| of that, each part mapped alone | sender 196 LUT4 and 138 flip-flops, receiver 397 and 147, bit timing 41 and 13 | `make synth` |

The size is a mapping estimate. There was no place and route and no timing analysis.

**Why an outside reference.** 22 of the 37 caught bugs pass when the node only talks to a copy of itself. A wrong CRC polynomial is one of them: both sides are wrong in the same way and agree.

**What mkm-can does not check.** It gives a verdict for one frame, and for a stuff error also the bit. These things rest only on `follow()`, a small decoder in Python written for this folder: the bit where a CRC error, a form error or a good frame is reported, the ACK pulse, and when the next frame may start. `follow()` can share a wrong idea with the Verilog.

**What was found.** That happened. The comparison was green, and then a review of the code found three bugs. The tests came first and failed, then the fix:

- After an error the receiver waited for 11 recessive bits and could miss the next frame, which may start after 10. `follow()` had the same mistake.
- The node stopped following the bus as soon as it had a request to send, and could put its start bit into another node's frame.
- A dominant CRC delimiter was reported as a CRC error if the CRC was wrong too. It is a form error. `follow()` had the same mistake.

The planted bugs also showed three cases that no test covered: a start bit in the third pause bit, an edge early enough for a partial resync, and dominant bits right after a dominant last end-of-frame bit. All are tested now. No bug was found in mkm-can.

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
| `tools/mutants.py` | plants 38 bugs, one at a time |

**Synchronization.** A CAN frame carries no clock. The receiver counts clocks inside each bit and reads the line once, at three quarters of the bit. A sender's clock is always a little different, so the counter is corrected at each falling edge, because a bit starts there:

- Between frames, a falling edge is a start bit. The counter goes to 0. This is the hard sync.
- Inside a frame, the counter moves towards 0 by at most 1/8 of a bit. This is the resync. One bad edge can then not do much harm.

Bit stuffing makes this work. After five equal bits the sender adds the opposite bit, so a falling edge comes at least every 10 bits.

**Stuff bits.** They cover everything from the start bit to the last CRC bit. A stuff bit counts as the first bit of the next run. If the last CRC bit ends a run of five, one more stuff bit follows. The CRC does not include stuff bits.

**CRC check.** The receiver feeds the received CRC into its own CRC register. If all is right the register ends at 0.

**After an error.** The receiver waits for 8 recessive bits in a row, the delimiter, and then for the pause of 3 bits. A dominant third pause bit is already a start bit. Only after reset does it wait for 11 recessive bits.

**Noise.** CAN 2.0 has two rules that this follows: one synchronization per bit, and no resync after a dominant sample point. A hard sync may be taken again only if the bus did not stay dominant long enough (2 clocks, or 1/8 of a bit if that is more), so a spike on an idle bus does not hide the start bit after it.

## Adversarial tests and formal checks

`tb/tb_adv.v` drives the bus clock by clock. `make adversarial` runs glitches, spikes on the idle bus, start bits at every half clock, clock drift, cut frames, a stuck dominant line, random levels, reset at every bit, and requests back to back and during reception. Where the bus carries whole bits, `follow()` says what must be received.

`make formal` proves two things with yosys and z3, by bounded search and induction: the sender never puts six equal bits in the stuffed region, and inside a frame two sample points are `CLKS_PER_BIT` +- SJW clocks apart, whatever the line does. The second one failed before the rules above were added. It assumes `hard_en` is low. Nothing is proven about the receiver or the whole node.

**Limits found.** At 12 clocks per bit a 2 clock spike early in a start bit can still lose the frame. A spike of 2 clocks or more on an idle bus counts as a start bit, so a real start bit within the same bit is not synced to. The tolerance table above was measured with long pauses. For a frame that starts in the third pause bit they are smaller on the fast side: -0.75 % to +2.00 % at 16 clocks per bit, -0.75 % to +1.75 % at 12, -1.25 % to +2.00 % at 25 (`make adversarial`, 100 runs of 3 frames per step).

## Where it differs from mkm-can on purpose

mkm-can's decoder is strict. It accepts only what its own encoder can produce. The Verilog follows CAN 2.0 for receivers in five places:

| Case | mkm-can | This receiver |
|---|---|---|
| length code 9 to 15 | form error | 8 data bytes |
| SRR bit dominant | form error | ignored |
| reserved bits r1 and r0 recessive | form error, or read as a CAN FD frame | ignored |
| last end-of-frame bit dominant | form error | the frame is good |
| CRC wrong and CRC delimiter dominant | CRC error | form error, at the delimiter |

4,654 bit strings have one of these. There the reference is `follow()`. On the 12,059 others `follow()` and mkm-can must agree, and they do.

## Run it

Needs `make`, `gcc`, `git`, `python3`, `iverilog` and `yosys`.

```sh
make deps       # fetch mkm-can at the pinned commit
make compare    # both directions and two nodes
make tolerance  # how far may the bit rates differ?
make mutants    # 38 planted bugs
make synth      # yosys cell counts
make adversarial  # the attacks, then the planted bugs they must catch
make formal     # two properties and their planted bugs; needs z3
```

## Not done

For the next milestone the sender must also change in three ways. It must keep syncing to the bus while it sends, at least during arbitration. It must join when another node starts in the third pause bit. It must keep the header and the data, because today they are shifted out and gone when a retry needs them.

- **No arbitration.** Two nodes must not start at the same time. The sender does not compare the bus with what it sends, so it has no bit errors either. This is the next milestone.
- No error frames, overload frames, error counters, error passive or bus-off. After an error the receiver only reports it and waits for the delimiter and the pause.
- No automatic retry. `tx_acked` tells whether somebody acknowledged.
- No registers, buffers, filters or interrupts, and no connection to the RISC-V core. A received frame stays on the outputs until the next start bit.
- The bit timing is simpler than in a real controller. The sample point is fixed, and there is one sample per bit.
- No model of wire delay, transceivers or metastability.
- No CAN FD.
- The two implementations are separate code, but they have the same author and the same kind of AI assistant. A shared wrong idea about CAN would not show. `build()`, which makes the unusual frames, uses mkm-can's CRC. Nothing was compared with a real controller.
