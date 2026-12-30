# can: a CAN 2.0 node with arbitration, error frames and error counters

Verilog that sends and receives classic CAN 2.0 frames: standard and extended ids, data and remote frames, 0 to 8 data bytes. When several nodes start together, the lowest id wins and the others receive that frame and then try again. After an error all nodes send error flags and the frame is sent again. A node with many errors goes error passive and then bus-off. **It is the protocol part of a CAN controller, in simulation only.** It was tested in simulation on one bus with a controller by somebody else, the OpenCores CAN core. `make regs` tests a register block with a receive buffer around it. There are no filters, and it never saw real hardware, so do not put it on a real bus yet. Two [RISC-V computers](../riscv/CAN.md) in this repository talk to each other through it.

**It ran in simulation (Icarus Verilog) and in yosys. It was not put on an FPGA or a chip, and it never saw a real CAN bus or a real CAN controller.** Built with Claude Code (Opus 5.6) as a coding assistant.

Most of the work is the checking. Every bit is compared with a second implementation: the C encoder and decoder of [mkm-can](https://github.com/martin-k-m/mkm-can), written earlier for another project. Its bus simulator says who wins arbitration. CI fetches it at a pinned commit and does not change it.

## Results

From the CI run of 24 Dec 2026 (UTC), with yosys 0.33. Most vectors run at 16 clocks per bit, a smaller set at 12 and at 25.

| What | Result | Command |
|---|---|---|
| Verilog sends, mkm-can's encoder is the reference | 6,326 random frames, every bit on the bus is the same | `make compare` |
| Verilog receives | 16,713 bit strings: 7,613 damaged on purpose, 1,200 with dominant bits soon after the frame. Result, bit position and ACK pulse are as expected for all | `make compare` |
| of these, judged by mkm-can's strict decoder | 12,059: it says 7,134 good, 2,276 CRC, 2,306 stuff and 343 form errors. The Verilog says the same | `make compare` |
| Two Verilog nodes on one bus, clocks 0.4 % apart | 1,400 frames received and acknowledged | `make compare` |
| Two or three nodes ask to send within 40 bits, clocks and delays up to the limits below | 5,200 rounds, 4,018 of them with two or three nodes in the first arbitration. Winner, order, contents and every bit on the bus are as mkm-can's bus simulator says. 8,428 times a node lost, and each time it received the winner's frame and then sent its own | `make bus` |
| of these, a late request that joined a start bit already on the bus | 709 times | `make bus` |
| Start bits played by the testbench around a request, also in the third pause bit | 700 rounds, winner as mkm-can says | `make compare` |
| The sender reads one of its own bits wrong, each bit of 12 frames | 959 rounds. It stops at that bit, or takes it for lost arbitration where CAN says so | `make bus` |
| Good frames get through while two bit rates differ by (400 frames per step of 0.25 %, no delay) | 16 and 25 clocks per bit: -1.50 % to +2.25 %. 12 clocks: -1.00 % to +1.75 %. **This is not an oscillator tolerance**, see below | `make tolerance` |
| One sender and two receivers, own clocks and delays, some bits read wrong by one node only | 1,500 frames, 1,522 receivers with a wrong bit. Every node reports what it must | `make bus` |
| Short spikes inside a frame, away from the sample point | 500 frames, nothing lost | `make bus` |
| Error counters alone, against the 12 fault confinement rules | 27 directed tests with numbers worked out by hand, 80 steps, and 400,000 random steps against a table in Python. All the same. A request to leave bus-off that lasts one clock works at each of 16 places in a bit | `make fce` |
| One wrong bit: every bit after the start bit of 25 frames, and the 14 bits after each frame, read wrong by all nodes, by the sender or by one receiver | 5,622 rounds, every bit, pin, role and counter as the Python node says. No frame is lost. 175 times a receiver got a frame twice, always when CAN itself does that | `make errors` |
| Many wrong bits, nodes start with different counters | 8,800 rounds, all the same, at 32 clocks per bit | `make errors-dense` |
| the same rounds and delays at 16 clocks per bit | 14 of 8,800 differ. See "Limits found" | `make errors-dense` |
| A wrong bit at each place of a frame, a flag, a delimiter and the pause, for active and passive nodes | 1,248 rounds, all the same | `make errors` |
| A small part of all these rounds with prescaler 2 and 4, 16 quanta per bit | 749 rounds each, all the same | `make errors` |
| A node alone on the bus | It tries for ever and its transmit counter stops at 128. 6 rounds, 894 tries | `make errors` |
| A node that cannot pull the bus low any more | bus-off in 24 of 24 rounds. 18 were asked to come back and did, after exactly 128 groups of 11 recessive bits. 6 were not asked and stayed off | `make errors` |
| The bus stuck dominant for 6 to 400 bits | 600 rounds, all the same | `make errors` |
| Planted bugs in the error handling | 42 of 42 caught, and 25 of 25 in the counters alone | `make errors-mutants`, `make fce` |
| Planted bugs in the rest | 51 of 52 caught. The other one, a single flip-flop on the bus input, cannot be seen in simulation | `make mutants` |
| Size of the node, yosys iCE40 estimate | 906 LUT4 and 341 flip-flops, no latches | `make synth` |
| each part mapped alone | protocol 506 LUT4 and 160 flip-flops, serializer 151 and 28, bit timing 129 and 22, error counters 107 and 31 | `make synth` |

The size is a mapping estimate. For place and route see "Clock speed".

## Against a controller by somebody else

`make interop` puts our node on one bus with the [OpenCores CAN core](https://github.com/freecores/can) by Igor Mohor, written from 2002 to 2006. It has the registers of an SJA1000. It shares no author with this folder, so it can show a wrong idea that the Verilog, `noderef.py` and mkm-can have in common. CI fetches it at a pinned commit. It is not in this repository. The project has no license file, but its source files name the LGPL 2.1 or later as their license. The testbench uses it like a chip: it writes and reads its registers.

**No bug was found in our node.** Everywhere the two disagree, the Bosch text says what our node does.

| What | Result |
|---|---|
| Frames in both directions, standard and extended, data and remote, length codes 0 to 15. Only two nodes, so every ACK comes from the other design | 1,000 of 1,000 received and acknowledged |
| Two and three nodes start together | 2,000 rounds. Our nodes won the first arbitration 1,163 times, the other core 837 times. All losers received the winner's frame and then sent their own |
| the same 3,000 rounds bit by bit | every level, pin and counter is the same |
| Every bit after the start bit of 5 frames, and 14 bits after each frame, read wrong by all nodes, by the sender or by one receiver | 1,452 rounds. Both designs sent flags in all of them, and the sender sent its frame again when it had to. No frame was lost. 118 times the other core gave out wrong data, see 1 below |
| Those and more: random wrong bits, chosen places, error-passive nodes, a stuck bus, clocks up to 0.6 % off | 3,004 rounds. 2,435 are the same in every bit, pin and counter, 569 differ |
| the same rounds, after changing the 10 places below in the other core | all 3,004 are the same |
| Bus-off of the other core | silent in 12 of 12 rounds. 9 were asked to come back and did, after 128 groups of 11 recessive bits. It then waits for 11 more before it sends. Our node does not |
| Bugs planted in our sender and receiver alike, which two copies of our node would not notice | 4 of 4 seen |

**Where the other core differs from CAN 2.0.** Each one was checked against the [Bosch text](https://customdesignspros.github.io/wp-content/uploads/CAN-specification.pdf). For each the test makes a small change in a copy of the other core that lives only during the test. With all changes no round differs. With any one of them missing, some do, except that change 10 would repair 8 too: both are one missing step, met in two ways. So 8 is shown with both left out. So these ten explain everything that was seen. Two of them, 8 and 9, only showed up in a longer run with other random numbers, and 10 was found in a review, so there can be more that no round has met yet.

| | The other core | Bosch CAN 2.0 |
|---|---|---|
| 1 | When a frame breaks off in its data or its CRC, a byte counter keeps its value. The next good frame then has its bytes in the wrong places in the receive buffer. If the broken frame had 1 to 4 bytes and the next one has as many, all the data of the broken frame comes out under the new id. The test shows this in 20 of 20 rounds | Part B, 5: a frame without an error is valid |
| 2 | It stays "transmitter" after it lost arbitration, and in a frame that follows its own without an idle bit. So it waits 8 bits as a receiver, takes a dominant last bit as an error, or counts on the wrong counter | Part B, 3.4: transmitter only of its own message, and only until it loses arbitration |
| 3 | After a lost arbitration it does not join a frame that starts in the third pause bit | Part B, 3.2.5, note: it starts to send there |
| 4 | A recessive stuff bit in the id that is read dominant also counts as lost arbitration | Part B, 8, rule 3, exception 2: a stuff error of a transmitter. The general text on arbitration (Part B, 2) says that such a unit has lost arbitration, so it could be read the other way. The exception is the more specific rule |
| 5 | The same for the stuff bit right after RTR: it counts nothing | Part A, 7, rule 3, exception 2: only before the RTR bit. This rests on Part A. Part B alone is not clear here |
| 6 | For rule 6 it counts dominant bits during the passive flag, also when they are not in a row | Part B, 8, rule 6: 8 in a row after the flag |
| 7 | An error-passive sender that reads a start bit in the last of its 8 suspend bits joins the arbitration with its own frame | Part B, 3.2.5: it becomes receiver |
| 8 | If an overload frame breaks off the error frame that brings a counter to 128, it stays error active. So it sends again without the 8 suspend bits | Part B, 8, rule 9: error passive from 128 on |
| 9 | A sender that finds an error at its last CRC bit stores its own broken frame as a received one, if an overload frame then breaks off the error frame. Only the sender can do this | Part B, 5: valid only without an error |
| 10 | If dominant bits after an overload flag bring a counter to 128, it stays error active. So it sends again after 11 bits and not after 19 | Part B, 8, rules 6 and 9 |

**One more, from reading only.** Its `can_btl.v` allows a hard sync in all three pause bits. The Bosch addendum of 1997, point 5, names only the end of the pause. No round here shows a difference that comes from this.

**A workaround in the testbench.** The other core takes 1 off its transmit counter when it first finds the bus free after its reset mode. Rounds that start with a counter above 0 would then be off by 1. So `tb/tb_interop.v` writes one more than wanted. This also hides the effect itself, and it is not one of the ten.

**What this does not show.** The rounds with wrong bits come from `errors.py`, and `noderef.py` says what is wanted there. The other core confirms it. The changes were made by the same session that wrote our node, each from the text. The other core changes its state error passive at the end of an error frame and not at the error, so that signal is not compared, but its flags and waiting times are. After its bus-off a round is not compared any more, because an SJA1000 then needs its software. The rounds with clocks that are off compare the frames, not each bit.

## Clock speed

`make timing` places and routes the node for an iCE40 UP5K with yosys 0.72 and nextpnr 0.11.1, both pinned. `fpga/pnr_top.v` puts registers around it, because the node has more pins than the package.

| | Node and registers around it | Slowest of 10 seeds | Median | Fastest |
|---|---|---|---|---|
| Bit timing can be changed | 977 LUT4, 1,276 of 5,280 logic cells | 19.0 MHz | 19.7 MHz | 20.5 MHz |
| Bit timing fixed to 500 kbit/s from 12 MHz | 911 LUT4, 1,197 of 5,280 logic cells | 22.7 MHz | 23.1 MHz | 23.7 MHz |

The node alone is 846 LUT4 and 341 flip-flops with this yosys. The slowest path goes from the bit timing to an error counter or the receive data.

The board that the RISC-V SoC is made for runs at 12 MHz. **This is the estimate of nextpnr's timing model for this chip, not a measurement on one.** The node was placed alone. Together with the SoC it makes 13.2 MHz, see [riscv/CAN.md](../riscv/CAN.md#size-and-speed). The ways from the rx pin and to the tx pin are not in these numbers.

**Why an outside reference.** 36 of the 51 caught bugs pass when the node only talks to a copy of itself. A wrong CRC polynomial is one of them: both sides are wrong in the same way and agree.

**What mkm-can does not check.** It gives a verdict for one frame, and for a stuff error also the bit. These things rest only on `follow()`, a small decoder in Python written for this folder: the bit where a CRC error, a form error or a good frame is reported, the ACK pulse, and when the next frame may start. `follow()` can share a wrong idea with the Verilog.

**What was found.** That happened. The comparison was green, and then a review of the code found three bugs. The tests came first and failed, then the fix:

- After an error the receiver waited for 11 recessive bits and could miss the next frame, which may start after 10. `follow()` had the same mistake.
- The node stopped following the bus as soon as it had a request to send, and could put its start bit into another node's frame.
- A dominant CRC delimiter was reported as a CRC error if the CRC was wrong too. It is a form error. `follow()` had the same mistake.

The planted bugs also showed three cases that no test covered: a start bit in the third pause bit, an edge early enough for a partial resync, and dominant bits right after a dominant last end-of-frame bit. All are tested now. No bug was found in mkm-can.

Error handling brought two more. A recessive stuff bit right after the RTR bit of a standard frame was taken for a stuff error in the arbitration field. It is a bit error and counts 8, as Part A of the Bosch text says. And no test had such a frame, which again a planted bug showed.

## How it works

| File | What |
|---|---|
| `rtl/can_btl.v` | finds where each bit starts and when to read it |
| `rtl/can_crc15.v` | the CRC, one bit at a time |
| `rtl/can_bsp.v` | the one state machine that follows the frame on the bus, received or sent. Removes stuff bits, checks everything, and decides what goes on the bus |
| `rtl/can_txser.v` | turns the frame in the buffer into bits: id to CRC, with stuff bits |
| `rtl/can_fce.v` | the two error counters and the states error passive and bus-off |
| `rtl/can_node.v` | all together, with the buffer for one frame to send and two pins for a transceiver |
| `rtl/can_regs.v`, `tb/tb_regs.v`, `tools/regs.py` | eight registers, a mailbox and a buffer for 16 received frames, with a test of their own. See [riscv/CAN.md](../riscv/CAN.md) |
| `tb/tb_can.v` | plays vectors from a file and logs what happens. It judges nothing |
| `tb/tb_bus.v`, `tools/bus.py` | three nodes on one bus, each with its own clock, delay and wrong bits |
| `tools/canref.py` | mkm-can's encoder, decoder and bus simulator through ctypes, and `follow()`, a small decoder in Python |
| `tb/tb_fce.v`, `tools/fce.py`, `tools/faultref.py` | the error counters alone, against the 12 fault confinement rules written as a table in Python |
| `tools/compare.py` | makes the vectors and compares |
| `tools/mutants.py` | plants 52 bugs, one at a time |
| `tb/tb_interop.v`, `tools/interop.py` | our node and the OpenCores core on one bus |
| `fpga/pnr_top.v`, `tools/pnr.py` | place and route for the iCE40 UP5K |
| `tb/tb_err.v`, `tools/errors.py`, `tools/noderef.py` | three nodes with wrong bits, compared bit by bit with a node written in Python from the Bosch text |

**Synchronization.** A CAN frame carries no clock. The receiver counts clocks inside each bit and reads the line once per bit, in these tests at three quarters. A sender's clock is always a little different, so the counter is corrected at each falling edge, because a bit starts there:

- Between frames, a falling edge is a start bit. The counter goes to 0. This is the hard sync.
- Inside a frame, the counter moves towards 0 by at most SJW, here 1/8 of a bit. This is the resync. One bad edge can then not do much harm.

Bit stuffing makes this work. After five equal bits the sender adds the opposite bit, so a falling edge comes at least every 10 bits.

**Time quanta.** A bit has 1 sync quantum, then Prop_Seg and Phase_Seg1, then the sample, then Phase_Seg2. The lengths, the prescaler and the largest jump (SJW) are inputs. Prop_Seg pays for the way to the farthest node and back, because an ACK must arrive before the sample. An edge counts only if the last sample was recessive, and only once between two samples. So a short spike cannot move the counter far. The first version did not have these two rules, and three short spikes in one bit made it lose the frame.

**How exact must the clocks be?** The Bosch paper [The Configuration of the CAN Bit Timing](https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/8bit/19248/1/Bosch_The%20Configuration%20of%20the%20CAN%20Bit%20Timing.pdf) gives two conditions. For each clock they allow the smaller of these two:

- min(Phase_Seg1, Phase_Seg2) / (2 x (13 bits - Phase_Seg2))
- SJW / (20 bits)

| Clocks per bit | Prescaler | Segments | SJW | Longest delay, one way | Each oscillator may be off by |
|---|---|---|---|---|---|
| 16 | 1 | 1 + 7 + 4 + 4 | 2 | 1.5 clocks | 0.62 % |
| 24 (500 kbit/s from 12 MHz) | 1 | 1 + 13 + 5 + 5 | 4 | 4.5 clocks | 0.81 % |
| 96 (125 kbit/s from 12 MHz) | 4 | 1 + 13 + 5 + 5 | 4 | 24 clocks | 0.81 % |

`make tolerance` runs all three with that delay and with the clocks as far apart as the formula allows. No frame is lost. The first losses come at 1.75 % between two nodes. The test sends good frames only. `make errors` also has 800 rounds with one wrong bit and the clocks up to 0.6 % off. No frame is lost there either.

**Arbitration.** A dominant bit wins over a recessive one. Every node that sends compares the bus with its own bit at each sample. If it sent recessive and reads dominant while the id is on the bus, a frame with a lower id is there too. The node then sends nothing more. It is a receiver from this same bit on, because its state machine and its CRC have followed the bus all the time. Its own frame stays in the buffer and goes out after the next pause. `make demo` shows it:

```
node 0 wants to send id 0x2c5, node 1 wants to send id 0x2c1

node 0 TX ▁▁▁▁▁▁▁▁▔▔▔▔▁▁▁▁▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
node 1 TX ▁▁▁▁▁▁▁▁▔▔▔▔▁▁▁▁▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▔▁▁▁▁▔▔▔▔▁▁▁▁▁▁▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▔
bus       ▁▁▁▁▁▁▁▁▔▔▔▔▁▁▁▁▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▔▁▁▁▁▔▔▔▔▁▁▁▁▁▁▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▁▁▁▁▁▁▁▁▔
                                              ^ bit 9: node 0 sends recessive, reads dominant and stops
```

Four rules around it:

- After the id every difference is a bit error, and the sender sends an error flag. Sent dominant and read recessive is always an error, also for an ACK.
- A recessive stuff bit in the id that is read dominant is a stuff error, not lost arbitration.
- If a frame waits and another node's start bit is read first, the node takes it as its own and sends the first id bit next. The same holds in the third pause bit.
- A node also syncs while it sends. It ignores only a late edge while it sends dominant itself, because that is usually its own edge coming back.

**Stuff bits.** They cover everything from the start bit to the last CRC bit. A stuff bit counts as the first bit of the next run. If the last CRC bit ends a run of five, one more stuff bit follows. The CRC does not include stuff bits.

**CRC check.** The receiver feeds the received CRC into its own CRC register. If all is right the register ends at 0.

**After an error.** The node sends 6 dominant bits, the error flag, so that all others find an error too. Then it waits for 8 recessive bits in a row, the delimiter, and then for the pause of 3 bits. A dominant third pause bit is already a start bit. Only after reset does it wait for 11 recessive bits.

**Noise.** One exception to the rule of one sync between two samples: a hard sync may be taken again if the bus did not stay dominant long enough (2 quanta, or SJW if that is more). So a spike on an idle bus does not hide the start bit after it.

**Test mode.** `cfg_quiet` turns off the flags, the retry and the need for an ACK. The tests that play fixed bit strings, damaged ones too, use it, because `follow()` and mkm-can's decoder know no flags. `make errors` tests the node without it, and so do arbitration, races, spikes and tolerance.

## Errors and fault confinement

**Error flag.** A node that finds an error sends 6 dominant bits from the next bit on (after a CRC error: after the ACK delimiter). That breaks the rules for everybody, so all nodes send a flag. Then they wait for the first recessive bit and 7 more, then the pause of 3 bits, and the frame goes out again with a new arbitration.

**Overload flag.** It looks the same but counts nothing. It answers a dominant bit in the first two pause bits, in the last delimiter bit and, for a receiver, in the last end-of-frame bit.

**Counters.** `can_fce` counts errors: mostly 8 for a transmitter, 1 for a receiver, and 1 back for a good frame. From 128 on the node is error passive. Its error flag is then recessive, and after sending it waits for 8 more bits. From 256 on the transmit side the node is bus-off and silent. It comes back when `recover` was high for at least one clock during bus-off and the bus was then recessive for 128 times 11 bits. Both counters are 0 after that.

**A frame can arrive twice.** The receivers take a frame at the last but one bit, the transmitter only at the last. If the transmitter alone finds an error in one of these two bits, it sends the frame again. CAN is like that, and the tests expect it.

**Which rule was checked against which text**

| Rule | Text |
|---|---|
| Fault confinement 1 to 12 | [Bosch CAN 2.0](https://customdesignspros.github.io/wp-content/uploads/CAN-specification.pdf), Part B, chapter 8, and the [CiA data link layer slides](https://star.inp.nsk.su/~kozak/canbus/candll.pdf). They say the same |
| Rule 3, exception 2: only a stuff bit *before the RTR bit* | Bosch, Part A, chapter 7. Part B and the slides say only "during arbitration" |
| The receive counter stops once it is at 128 or more | Bosch, addendum of 1997, point 4 |
| Error flags, end of the passive flag after 6 equal bits, delimiter | Bosch, Part B, 3.2.3 |
| Overload flag, three places | Bosch, Part B, 3.2.4. For the last end-of-frame bit: addendum, point 3 |
| Pause, suspend transmission, late start in the third pause bit | Bosch, Part B, 3.2.5 |
| When a frame is valid | Bosch, Part B, chapter 5 |
| Hard sync in idle, suspend and the last pause bit | Bosch, addendum, point 5, and the slides |

ISO 11898-1 is not free and was not read. Four points are a choice of this design, because the Bosch text leaves them open:

- An error-passive node that has just sent does not join a frame that starts in its third pause bit. It receives.
- A bit error inside the node's own flag starts a new flag and counts 8 once.
- The frame in the buffer stays there over a bus-off.
- Rule 8 allows 119 to 127. The node takes 127.

One question is open: the hard sync is on from the sample point of the second pause bit to the sample point of the third. ISO 11898-1:2015 may also allow it for an edge earlier in the second bit. No free source was found that says so.

**How it was checked.** `tools/noderef.py` is a second node, in Python, written from the Bosch text as one piece of sequential code, without a state machine. `make errors` lets three Verilog nodes play the same rounds and compares every bit read, the pin, the role, both counters, both states and every report. Each node reads its own bits wrong. The reference has no clocks. When several nodes may start in the same bit, a slower one can take the start bit of a faster one, and the test accepts that. Wrong bits do not cover every start bit: never the first one of a round, and never one that two or more nodes send together. A start bit that one node sends alone in a later try is covered.

## Adversarial tests and formal checks

`tb/tb_adv.v` drives the bus clock by clock. `make adversarial` runs glitches, spikes on the idle bus, start bits at every half clock, clock drift, cut frames, a stuck dominant line, random levels, reset at every bit, and requests back to back and during reception. Where the bus carries whole bits, `follow()` says what must be received.

`make formal` proves four things with yosys and z3, by bounded search and induction. The first two: the sender never puts six equal bits in the stuffed region, and inside a frame two sample points are one bit +- SJW apart, whatever the line does. The second one failed before the rules above were added. It assumes `hard_en` is low, a prescaler of 1, and one fixed set of segments and SJW for each of 12, 16 and 25 clocks per bit, so the 96 clock timing with prescaler 4 is not covered. 

- **The counters** (`can_fce`): they change only by the amounts of the rules, bus-off ends only after 128 groups of 11 recessive bits, and a node that sees nothing but missing ACKs never gets to bus-off. This mostly limits what may change. That the counters do count when a rule asks for it is checked in simulation (`make fce`). Assumed: one event at a time.
- **The protocol machine** (`can_bsp`), for any wire: a bus-off node never pulls the bus low, an error-passive node answers an error with 6 recessive bits, and every other flag is 6 dominant bits and then a recessive one. Assumed: samples and bit starts take turns, bus-off lasts 2 bits or more, and the test mode is off.

Nothing is proven about what the receiver receives, or about the whole node.

**Limits found.** With many wrong bits in several nodes, a node can read one bit too many or too few: 14 of 8,800 random rounds at 16 clocks per bit and the longest delay. With the same rounds and delays at 32 clocks per bit it is 0, so it is the bit timing and not the protocol. The way from node to node takes the delay of the wire and about 3 clocks inside the nodes. When flags of several nodes follow each other, the nodes sync to different edges and drift apart. One case was followed bit by bit: a late node read one idle bit less, because the next start bit came just before its sample point. It got the frame right. At 12 clocks per bit a 2 clock spike early in a start bit can still lose the frame. A spike of 2 clocks or more on an idle bus counts as a start bit, so a real start bit within the same bit is not synced to. The tolerance table above was measured with long pauses. For a frame that starts in the third pause bit they are smaller on the fast side: -0.75 % to +2.00 % at 16 clocks per bit, -0.75 % to +1.75 % at 12, -1.25 % to +2.00 % at 25 (`make adversarial`, 100 runs of 3 frames per step).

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
make regs       # the register block, and 24 planted bugs
make fce        # the error counters alone, rules 1 to 12
make compare    # both directions and two nodes
make bus        # three nodes, own clocks and delays, arbitration
make errors     # error frames, retry, error passive, bus-off and recovery
make errors-dense    # many wrong bits in several nodes
make errors-mutants  # 42 planted bugs
make interop    # our node and the OpenCores core on one bus
make timing     # place and route, needs: pip install -r fpga/requirements.txt
make demo       # two nodes start together and one goes quiet
make tolerance  # how far may the bit rates differ?
make mutants    # 52 planted bugs
make synth      # yosys cell counts
make adversarial  # the attacks, then the planted bugs they must catch
make formal     # four proofs and their planted bugs; needs z3
```

## Not done

- **No real hardware.** The OpenCores core is also only simulated here. No FPGA, no transceiver, no STM32.
- The OpenCores core was not tested in its basic mode, with filters, with three samples per bit, or as the only one with a clock that is off.
- A request cannot be taken back, and there is no one-shot mode. The node tries until the frame is out.
- Two different frames with the same id at the same time are not tested. CAN forbids them.
- mkm-can's simulator has no pause between frames. The test expects 3 recessive bits there, or 2 as seen by a slower node that reads a faster node's start bit in its third pause bit (43 times).
- mkm-can's simulator lets all nodes start at the same bit. Which node was early enough to take part comes from the times in the testbench. At the limit, where it depends on the phase of a clock, both answers are accepted. That was so in a few rounds only, and `make bus` prints how many.
- On an iCE40 all flip-flops start at 0, so the tx pin would be dominant from power-up to the first clock with reset. `can_regs.v` keeps the pin recessive until the node is switched on. `can_node` alone does not.
- No filters. Registers, an interrupt line and a receive buffer are in `rtl/can_regs.v`, for the [RISC-V computer](../riscv/CAN.md). In `can_node` itself a received frame stays on the outputs until the next start bit.
- The delay in the tests is one number for each node and direction. No model of a real cable, of transceivers or of metastability.
- No CAN FD.
- The Verilog, `noderef.py` and mkm-can are separate code, but they have the same author and the same kind of AI assistant. `make interop` is the check against a wrong idea that they share. `build()`, which makes the unusual frames, uses mkm-can's CRC. Nothing was compared with a real controller chip.
