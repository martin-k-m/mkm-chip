# Two small computers talk over CAN

The RISC-V computer of [SOC.md](SOC.md) with the CAN node of [../can](../can/) on its bus, and a C driver. Two of them share one simulated wire and exchange messages of up to 4,095 bytes with the ISO-TP code of [mkm-can](https://github.com/martin-k-m/mkm-can).

**Everything here is simulation, and size and speed estimates by yosys and nextpnr. There was no FPGA, no transceiver and no real CAN bus.** Built with Claude Code (Opus 5.6).

```
  computer A                                       computer B
  two.c       question, compare, print             two.c       invert, send back
  isotp.c     cut into frames (mkm-can)            isotp.c
  chipcan.c   driver, interrupt, ring of 64        chipcan.c
  -------- 0x1000_0020 ---------                   -------- 0x1000_0020 ---------
  can_regs.v  mailbox, 16 frame buffer             can_regs.v
  can_node.v  bits, arbitration, errors            can_node.v
      |                                                |
      +----------------- one wire ---------------------+
```

## The registers

Eight words at `0x1000_0020`. Whole words only. **A read never changes anything**, so a load that is made twice does no harm.

| Offset | Write | Read |
|---|---|---|
| `0x00` | `TX_ID`: id, bit 30 remote, bit 31 extended | `RX_ID`, the same layout |
| `0x04` | `TX_DATA0`: bytes 0 to 3, byte 0 in the low bits | `RX_DATA0` |
| `0x08` | `TX_DATA1`: bytes 4 to 7 | `RX_DATA1` |
| `0x0c` | `TX_SEND`: length code. This write sends | `RX_LEN` |
| `0x10` | `COMMAND`: 1 next received frame, 2 clear "lost", 4 clear the last error, 8 come back from bus-off | `STATUS`: 1 mailbox free, 2 all sent, 4 frame received, 8 frame lost, 16 error passive, 32 bus-off, 64 on |
| `0x14` | `SETUP`: bit timing, bit 31 switches the node on | the same |
| `0x18` | | `ERRORS`: transmit counter in bits 8 to 0, receive counter in 23 to 16, last error in 26 to 24 |

The exact bits are at the top of [`can_regs.v`](../can/rtl/can_regs.v).

**Sending.** The four words are a mailbox in front of the buffer that the node has already. So two frames can wait, and they leave in the order they were written. The node repeats a frame until it is out, also after a bus-off.

**Receiving.** A received frame raises the interrupt line of the core. The handler in `chipcan.c` copies it into a ring of 64 frames in RAM and tells the hardware to show the next one. `chipcan_recv` takes frames out of the ring. The handler alone writes `head`, the program alone writes `tail`, so they need no lock.

16 more frames wait in block RAM. If the ring is full, the handler switches its interrupt off and leaves the frames there, until `chipcan_recv` has made room. If those 16 places are full too, the next frame is lost, the others stay, and a status bit says so. So a program can be away for 80 frames. How long that is depends on the frames. With 8 bytes each, a full bus needs about 20 ms for them. Empty frames are 47 bits long, and 80 of them take only about 7.5 ms. Before, it was 16 frames: about 4 ms, or 1.5 ms with empty ones.

The ISO-TP block size is 16 too: the sender stops after 16 frames and waits for permission. With only these two computers on the wire no frame of a message is lost. On a bus with more nodes there is still no guarantee: there are no filters, so frames of others take places too, and a program that is away for too long can lose one.

**Bus-off.** The node never comes back by itself. The program asks for it with `COMMAND` 8. That is what CAN wants, because a broken node should not return without somebody deciding it.

**Power-up.** An iCE40 flip-flop starts at 0, and 0 is dominant on a CAN wire. The pin is therefore `node | off`, and `off` is true from the first moment.

## The memory

The program with ISO-TP is 5.4 KB. The 4 KiB of `soc.v` are too small, and they are built twice, because an iCE40 block RAM has one read port and the core reads instructions and data in the same clock. There are not enough block RAMs to double that. So the memory is split:

| Address | Size | What | Read by |
|---|---|---|---|
| `0x8000_0000` | 8 KiB | program, block RAM | instruction port only |
| `0x8000_2000` | 1 KiB | constants, block RAM | loads and stores |
| `0x8000_4000` | 48 KiB | data and stack, the UP5K's big single-port RAM (SPRAM) | loads and stores |

The big RAM cannot be filled by the configuration. In simulation it starts unknown (x), so a program that forgets to clear a variable would show it.

`soc_can.v` is a file of its own, so the numbers measured for `soc.v` stay valid.

## Where the C code comes from

`make two` takes `isotp.c`, `can.c` and their headers from mkm-can at commit `15f4c8a` (pinned in [`../can/Makefile`](../can/Makefile)) and compiles them unchanged. Nothing is copied into this repository. From `can.c` the linker keeps only the length helpers and the frame check, because the bits are made in hardware.

Written here: the driver [`chipcan.c`](sw/can/chipcan.c), the program [`two.c`](sw/can/two.c), and `memcpy` and `memset`, because there is no C library. The rule for the pause between frames (STmin) follows mkm-can's own `drivers/bxcan_isotp.c`: count from the moment the frame is out, not from the moment it is handed over.

## Results

From CI runs of 30 Dec 2026 (UTC), after the interrupt was added. Simulated with Icarus Verilog. Both computers run the same program. One is told over its serial port to ask. It sends a message, the other one inverts every bit and sends it back, and the first one compares.

| What | Result | Command |
|---|---|---|
| Messages of 5, 100, 600 and 4,095 bytes there and back, 100 bytes with pauses of 2 ms, and 100 bytes with B asking | all right at the first try, 1,528 frames. mkm-can's C decoder read each one from the wire, and Python put the messages together again | `make two` |
| 4,095 bytes there and back | 1,246 frames in 309 ms of simulated time. Never more than 1 of the 16 places in the receive buffer was in use | `make two` |
| 600 bytes, about 1 bit in 2,000 read wrong by A, B or both, 4 runs | 41 frames broken off, all messages arrive at the first try | `make two-errors` |
| the same, 1 bit in 700, 6 runs | 214 frames broken off. 4 messages at the first try, 2 at the second | `make two-errors` |
| the same, 1 bit in 250 for the first 90 ms, 4 runs | bus-off once or twice in each run. All come back and the message arrives, at the second or third try | `make two-errors` |
| The wire of A is cut in the middle of a message until A is bus-off | the driver asks for the way back, the frame is still there, and the same message goes on. 2 of 2 | `make two-errors` |
| The last bit of one frame is wrong for the sender only, so the receiver gets it twice | ISO-TP gives the message up, the program sends it again, the second try is good | `make two-errors` |
| B is not there, or goes away in the middle of a message | A tries 8 times, prints `FAIL` and lights the red LED. Before, it hung without a word | `make two-errors` |
| B comes 60 ms late | the third try is good | `make two-errors` |
| A goes away during the answer, comes back and asks again | B says that it gave up, and answers the next question at the first try | `make two-errors` |
| 75 frames in a row to a program that prints for 22 ms before it looks | with interrupts all 75 arrive, in order. The same program with the driver that polls gets 17 of them, and the hardware says that frames were lost | `make two-late` |
| A program with interrupts on breaks its stack pointer and uses it | the red LED lights up. The trap entry looks at `mcause` before it touches the stack | `make two-late` |
| The ring is full, and two more frames come while the program takes the first two out: once for each of 600 clocks. A stand-in replaces the CAN node here | all 66 frames in order in all 600 runs | `make two-late` |
| Planted bugs in `soc_can.v` and in the driver | 22 of 22 caught | `make two-bugs` |
| The iCE40 netlist of both computers, 100 bytes there and back | as expected, all 32 frames decoded from the wire | `make two-gates` |
| The registers alone, against a bare `can_node` | 782 checks, and 24 of 24 planted bugs caught | `make regs` in `../can` |

**Two bugs that hide each other.** If the driver turns the bytes of a word around both when it sends and when it receives, the two computers understand each other perfectly. Only the check on the wire sees it. It is one of the 15.

**Why 1 bit in 250 ends in bus-off.** A transmitter counts 8 up for a broken frame and 1 down for a good one. With more than one broken frame in nine the counter rises, as long as the node sends. (With 60 ms of errors, not 90, 2 of 10 runs ended before it got there: A sends nothing while it waits for a lost answer.) A frame has about 125 bits. So this is CAN doing what it should, not a fault.

### Size and speed

iCE40 UP5K, yosys 0.72 and nextpnr 0.11.1, 10 seeds, `make two-timing`. The board clock is 12 MHz. Estimates, nothing ran on a chip.

| | Logic cells | LUT4 | Flip-flops | Block RAMs | SPRAM | Fmax, median | lowest to highest |
|---|---|---|---|---|---|---|---|
| `soc.v`, for comparison | 3,765 of 5,280 | 3,121 | 1,040 | 26 of 30 | 0 | 12.4 MHz | 12.03 to 13.0 |
| `soc_can.v` before the interrupt, `LOAD_USE = 2` | 5,007 | 4,043 | 1,578 | 30 of 30 | 2 of 4 | 13.2 MHz | 13.0 to 13.6 |
| `soc_can.v` with `LOAD_USE = 1`, as in `soc.v` | 5,133 | 4,180 | 1,580 | 30 of 30 | 2 of 4 | **11.6 MHz, too slow** | 11.2 to 11.8 |
| **`soc_can.v`, `LOAD_USE = 2`** | **5,047 (96 %)** | 4,090 | 1,580 | **30 of 30** | 2 of 4 | **13.3 MHz** | 12.6 to 14.2 |

**The interrupt costs 40 logic cells and no clock speed that can be seen.** The median hardly moved, and seeds differ more than that.

**It fits, but the chip is full.** All 10 seeds make 12 MHz, the slowest with 5 % to spare. There is no block RAM left and 233 logic cells. The next feature needs something else to go, for example the branch predictor, which has 6 block RAMs.

With `LOAD_USE = 2` a loaded value goes to the register file first, and an instruction right behind its load waits one clock more. [SOC.md](SOC.md#the-next-step-measured-but-not-switched-on) measured that and left it off. Here it is what makes the clock.

yosys 0.72 stops with a failed assertion when it takes the error code of `can_bsp` for a state machine. The script tells it not to (`fsm_encoding`). The Verilog is unchanged.


## Limits

- Simulation without delays inside the chip, and tool estimates. The netlist was simulated with short messages only.
- One bit rate, 500 kbit/s from 12 MHz. The clocks of the two computers differ by 0.3 %, each way over the wire takes 200 ns.
- Two computers. Arbitration between them happens only by chance. `../can` tests it with three nodes.
- The receive buffer was filled to the last place only in the test of the registers, with 4 places, not 16. In the two computers one place was enough.
- Metastability is not modelled, so a missing synchronizer on the CAN pin would not show.
- There are no filters: software sees every frame. A program that is away for more than 80 frames still loses some.
- The interrupt was moved over every clock of two calls of `chipcan_recv`, with a full ring. It was not moved over the rest of the C program. The compiler decides the order of the instructions, so this holds for GCC 15.2 and the options used here.
- Only a received frame interrupts. The program still polls for room to send, for bus-off and for the serial port.
- A store to the serial port while it is busy holds the interrupt up, by at most 1,040 clocks. That is about a third of a frame with 8 bytes, and a little less than an empty frame.
- The core runs with `LOAD_USE = 2`. The formal checks of [README.md](README.md) run with 1 and with 2, with and without an interrupt line, and are bounded, not proofs. They check the core, not the CAN registers behind the line, the wiring in `soc_can.v` or the C driver. Those are only simulated. The variant with 2 was also simulated: the official tests, the trap tests, 200 random programs against Spike, and everything on this page.
- **Only one computer may ask at a time.** One that asks does not answer, so if both ask, both can fail. `two.c` does not notice that, and it was not tested.
- ISO-TP repeats nothing. `two.c` does: 8 tries in all, then it prints `FAIL` and lights the red LED. A try ends when no frame moved for 20 ms, or after 50 ms and a quarter of a millisecond per byte. The hardware repeats a frame for ever if nobody acknowledges it, so `two.c` then resets the node to get rid of it. That also clears the error counters. A node that is bus-off is not reset, because that would cut its wait short.
- A sender's "done" means that the last frame was given to the hardware. Only the answer proves that it arrived.
- A jump into the constants or the big RAM does not trap, it lands in the program again. A load from the program area gives constants.
- The driver, the registers, the testbench and the Python checks have one author and one AI assistant. The wire is read by mkm-can's decoder, which is older but from the same author. The node alone was tested against the OpenCores CAN core ([../can](../can/README.md)), but that core was not on this wire.
- The transceiver pins in `fpga/icebreaker_can.pcf` were never wired up.

## Interview questions

**1. Why does the write to `TX_SEND` start the frame, and not a separate bit?**
The length must be there anyway, and it is needed last. One store less, and the frame can never start half written.

**2. Why a "next" command, when the serial port forgets its byte on a read?**
Four words belong to one frame. With reads that change something, the order of the loads would matter, and a debugger that looks at the registers would lose frames.

**3. Why is a mailbox not enough for receiving?**
The shortest gap between two frames is three bits, 6 us or 72 clocks. A program that prints one letter is away for 1,000 clocks. The buffer costs two block RAMs and saves about 100 flip-flops compared with one mailbox made of registers.

**4. How can the interrupt handler and the program share the ring without a lock?**
Each index has one writer. The handler writes the frame first and `head` after it, the program copies the frame first and then writes `tail`. On one processor, with whole words, the other side sees the old index or the new one, never half of it.

Is that order tested? Yes: with `tail` written first, a frame that comes at the wrong moment lands on the one that is being read. `make two-bugs` plants that, and 66 of 600 runs show it. It needs a full ring, so a normal test does not.

**5. What if the ring is full when a frame comes?**
The handler must not wait, because the program that makes room does not run meanwhile. It cannot just return either: the line is still up, so it would be called again at once, for ever. So it switches `mie.MEIE` off, and `chipcan_recv` switches it on again.

**6. What happens when the last bit of a frame is disturbed at the sender only?**
The receiver has already taken the frame, and the sender sends it again. CAN allows that. ISO-TP sees the same number twice and gives the message up. So the program above it must be able to ask again.

**7. Why `LOAD_USE = 2` here and not in `soc.v`?**
With 1 no seed makes 12 MHz here, with 2 all do. The slow path in `soc.v` starts at a loaded value that goes straight into the ALU. Here the loaded word comes from four places, not two, and the chip is almost full. `LOAD_USE = 2` cuts that path. The instruction right behind a load waits one clock more.

**8. How do you know that the message really went over the wire?**
The testbench writes down every change of the wire. A Python script turns the levels into bits by their length, mkm-can's C decoder reads the frames, and the script puts the message together again and compares it with bytes it computed itself. It never looks inside the computers.
