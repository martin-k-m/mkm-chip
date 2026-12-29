# iCEBreaker: the first hour with a real board

Three small designs for one cheap FPGA board, a host script, and what to measure.

**Nothing here has run on real hardware.** No board has been bought or touched. The designs were simulated (Icarus Verilog), synthesized (yosys), placed, routed and packed (nextpnr, icepack). Every "you should see" below is an expectation, not a result.

Built with Claude Code.

## Try it without a board (ten minutes)

This runs the same Verilog that would go on the board, in simulation: a RISC-V core, its memory and the serial port. You need Python 3 and Icarus Verilog (`sudo apt install iverilog`, or `brew install icarus-verilog` on a Mac). Each run takes a few seconds.

```sh
git clone https://github.com/martin-k-m/mkm-chip
cd mkm-chip/boards/icebreaker
python3 try.py "hello there"
```

The computer prints its greeting and a list of primes, then sends your text back in capitals. The program it runs is [hello.c](../../riscv/sw/soc/hello.c).

Now break the serial link. `--speed` makes your side send faster (or slower, with a minus) than 115200 baud. Run each line and guess the result first.

```sh
T="the quick brown fox jumps over the lazy dog 0123456789"
python3 try.py "$T" --speed -4
python3 try.py "$T" --speed 4
python3 try.py "$T" --speed 6
```

In the reply, `!` means the computer lost a byte and `?` means it saw a bad stop bit. A `.` can also be `try.py` standing in for a byte that cannot be printed.

<details>
<summary>What happens, and why</summary>

- **-4 %:** every byte comes back. There is no clock wire, so the receiver restarts its count at each start bit. The error only adds up over ten bits.
- **+4 %:** each byte is read correctly, but near the end one is lost and `!` appears. You send faster than the computer can send the echo, so it falls further behind with every byte until a byte arrives before the last one was read. The UART holds only one. A short text does not show this.
- **+6 %:** mostly `?`. The receiver takes its last sample 9.5 of its own bit times after the start edge. By then your stop bit is over and the next start bit has begun.

The receiver on its own is proved in [uart-rx-proof.md](../../docs/checks/uart-rx-proof.md): for senders a few percent off at 32, 100 and 868 clocks per bit, and at 8 and 16 only for an exact sender. This design uses 104, which was not proved.

</details>

## The board

**[1BitSquared iCEBreaker](https://1bitsquared.com/products/icebreaker)** (Lattice iCE40 UP5K, SG48, 12 MHz clock). Prices checked on 27 Dec 2026, before shipping and tax:

| Where | Price | Stock seen |
|---|---|---|
| [1BitSquared](https://1bitsquared.com/products/icebreaker), V1.1b | USD 79.95 | sold out |
| [Mouser US](https://www.mouser.com/en/ProductDetail/1BitSquared/ICEBREAKER-V1_1?qs=%2BXxaIXUDbq3OxJgd6252Ow%3D%3D) | USD 80.00 | none, backorder (from a search result, the page did not load) |
| [Mouser France](https://www.mouser.fr/en/ProductDetail/1BitSquared/ICEBREAKER-V1_1?qs=%2BXxaIXUDbq3OxJgd6252Ow%3D%3D) | EUR 71.04 | in stock (from a search result) |

Check stock before counting on it.

Why this one:

- Programmer and serial port are on the board, over one USB cable.
- The vendor publishes the pin file, and [riscv/fpga/icebreaker.pcf](../../riscv/fpga/icebreaker.pcf) in this repository already targets this board.
- The RV32I computer fits: 74 % of the logic cells and 26 of 30 block RAMs.
- Two LEDs and a button on the board, five more LEDs on the break-off part, and Pmod sockets to probe signals.
- yosys, nextpnr-ice40 and icestorm are Ubuntu packages.

Cheaper: the [UPduino v3.1](https://www.tindie.com/products/tinyvision_ai/upduino-v31-low-cost-lattice-ice40-fpga-board/) has the same FPGA for USD 36 on 27 Dec 2026 (seller away then, until 1 Jan 2027). Its pins differ, so these files would need a new pin file and a new check of how its serial port is wired.

## What to buy besides it

| Thing | Why | Price seen 27 Dec 2026 |
|---|---|---|
| USB **data** cable | power, flashing, serial. Check your board's socket: the [V1.1b page](https://1bitsquared.com/products/icebreaker) says USB-C, older boards are Micro-USB. The shop page does not say a cable is included | a few dollars, not checked |
| [24 MHz 8-channel logic analyser](https://www.sparkfun.com/usb-logic-analyzer-24mhz-8-channel.html) with jumper wires, used with [PulseView](https://sigrok.org/wiki/PulseView) | the bit time and clock measurements. You need male ends to plug into the Pmod socket | USD 26.95 |
| Optional: [inline USB power meter](https://www.plugable.com/products/usbc-vameter) | current | about USD 30 to 55 (from search results) |

No scope is needed. A school lab scope does the same job if you have one.

## Pins

[icebreaker.pcf](icebreaker.pcf) copies the numbers from the vendor's [icebreaker.pcf at commit 92f9dae (the vendor moved to Codeberg)](https://codeberg.org/icebreaker-fpga/icebreaker-verilog-examples/src/commit/92f9dae53460b6c98c28e0537ba1584f0051b6a8/icebreaker/icebreaker.pcf). The on-board LEDs light at 0 and the break-off LEDs at 1, as the vendor's [hardware README](https://codeberg.org/icebreaker-fpga/icebreaker) says they are wired.

## Set up and build

```sh
sudo apt install git make iverilog yosys nextpnr-ice40 fpga-icestorm python3-serial usbutils
git clone https://github.com/martin-k-m/mkm-chip
cd mkm-chip/boards/icebreaker
make sim      # the three testbenches, each must print PASS
make synth    # cell counts
make pnr      # place and route, nextpnr timing
make time     # icetime, a second timing estimate (fails on the soc, see below)
make pack     # build/blink.bin, build/uart.bin, build/soc.bin
```

`make pnr` is the slow step, nearly all of it for the computer. On a busy laptop it took two minutes in one run and many minutes in another.

## Flash

`make flash TOP=blink` runs `iceprog build/blink.bin`, which writes the board's SPI flash, so the design stays after power off. Then `TOP=uart`, then `TOP=soc`. `make flash` does not run the icetime check, which the computer fails.

The board's USB chip has two ports. The first programs, the second is the serial port: `/dev/ttyUSB1` on Linux if nothing else is plugged in.

- **Linux:** if `iceprog` says it cannot find the device, run it with `sudo`. If `host.py` says permission denied on the serial port, run `sudo usermod -aG dialout $USER`, then log out and in.
- **WSL2:** WSL does not see USB by itself. Install [usbipd-win](https://github.com/dorssel/usbipd-win), then in an administrator PowerShell: `usbipd list`, `usbipd bind --busid X-Y`, `usbipd attach --wsl --busid X-Y`. If no `/dev/ttyUSB1` appears, try `sudo modprobe ftdi_sio`. None of this was tried with this board.

## Check each step

Do them in order. Do not go on until the step works.

| Step | Do | You should see | If not |
|---|---|---|---|
| 0 | plug in, `lsusb` | a device `0403:6010` | cable (charge-only?), usbipd |
| 1a | `iceprog -t` | it reads the flash chip's ID | driver or permissions |
| 1b | `make flash TOP=blink` | `VERIFY OK`. Green LED changes every 0.175 s, break-off LEDs count in binary every 0.35 s | LEDs dead: is the break-off part attached? |
| 1c | hold the user button | red LED on, count stays at 0 | pin file or polarity |
| 2a | `make flash TOP=uart`, then `python3 host.py /dev/ttyUSB1 echo` | `PASS: 256 of 256`, red LED off. The green LED flips per byte, so after 256 it ends where it started | try the other ttyUSB port. Red on: a byte was lost or had a bad stop bit (button clears it) |
| 3a | `make flash TOP=soc`, then `python3 host.py /dev/ttyUSB1 soc` and press the button when asked | the greeting and the primes, then `HELLO, CORE` | step 2 worked, so suspect timing: see below |

## What to measure

Probe points are on the Pmod 1A socket: `P1A1` is `probe[0]`, `P1A2` is `probe[1]`. Connect a ground pin of the same socket to the analyser ground. The signals are 3.3 V. Check the pin positions against the board's silkscreen before you connect.

Write down each number, the date, and the tool and its sample rate.

### 1. The clock (blink)

`probe[0]` is the clock divided by 12, so **1.000 MHz** expected. Measure across 1000 periods (1 ms). One 24 MHz sample is 42 ns.

| Result | Meaning |
|---|---|
| 1.000 MHz within the analyser's error | the clock arrives on pin 35 and the board's crystal is 12 MHz |
| another value | wrong clock assumption. Every time below scales with it |

The analyser's own clock is the reference and a cheap one is not calibrated. Do not quote parts per million.

### 2. The UART bit time (uart)

`probe[0]` is the transmit line, `probe[1]` the receive line. Capture at 24 MHz while `python3 host.py /dev/ttyUSB1 pattern` runs. `0x55` changes level at every bit, so measure from the start bit's falling edge to the rising edge of the stop bit (9 bits) and divide by 9.

| What | Expected | Meaning of the result |
|---|---|---|
| `probe[0]` bit time | **8.667 us** (104 clocks) | 0.16 % faster than the nominal 8.681 us of 115200 baud. Close to this: the divider and clock are as designed |
| `probe[1]` bit time | about 8.68 us | what the PC's side really sends. A difference of a few percent from `probe[0]` would break the link |
| start of `probe[1]` to start of `probe[0]`, one byte after a pause | about **82.7 us** (simulation: 82.71) | the receiver answers in the middle of the stop bit, as in the Verilog. Much longer: something else is buffering |

The 9-bit span is 78 us, so one sample is about 0.05 % of it. On this board the FPGA clock comes from the same 12 MHz crystal as the USB chip ([vendor README](https://codeberg.org/icebreaker-fpga/icebreaker)), so a working echo says little about clock accuracy.

In simulation the receiver takes back-to-back bytes from a sender that is 4 % slow to 5 % fast or so (see the [main README](../../README.md#uart-results-one-run-on-22-dec-2026-icarus-verilog-and-yosys-on-ubuntu-under-wsl2)). A board does not test those limits unless you change the baud rate on the PC.

### 3. Timing against the real clock (soc)

The clock is 12 MHz: **83.33 ns** per cycle. Results from this folder's build:

| Estimate | Seed 1 | Seed 2 | Against 12 MHz |
|---|---|---|---|
| nextpnr, after routing | 12.43 MHz (80.47 ns path) | 12.59 MHz | passes, by about 3 to 5 % |
| icetime (`make time`) | 11.91 MHz (83.96 ns) | 11.82 MHz (84.61 ns) | **fails, by about 1 to 2 %** |

**Timing is not settled.** The two tools disagree about whether the computer meets 12 MHz. icetime says in its report that its estimate is conservative. Blink and UART pass both with a wide margin. The repository's [riscv README](../../riscv/README.md) also records that this depends on the tool version. `make time` fails every time on the computer and keeps the report in `build/soc.rpt.part`. `make pack` still writes `soc.bin`; treat it as a build with no margin. To try another placement: `rm build/soc.asc && make pnr SEED=3`.

What a board run can show:

| Result | Meaning |
|---|---|
| greeting and echo are right, many times over | this chip, at this temperature and voltage, ran this program. It does **not** prove that timing is met: a typical chip is usually faster than the tool's worst case, and one program does not use every path |
| wrong or no greeting, while blink and echo work | possibly timing. Try another seed. If a 12 MHz build with a better estimate works, say that timing was the suspect, not that it was proved |
| wrong on every build | a design or pin fault. Simulate the same input first |

To find the real limit you would need the chip's PLL to raise the clock until it fails. That is not built here.

### 4. Current

Read the USB meter with the board idle after flashing each of the three designs. The meter sees the **whole board**: USB chip, regulators, LEDs and FPGA.

I have no expected number, and the differences may be below the meter's resolution. If blink and soc read the same, the honest result is "the FPGA's share could not be resolved". The vendor says each rail has a jumper or zero-ohm resistor for current measurement. Using those may mean soldering, so leave it for later.

## Results of the tools (no board)

Ubuntu 26.04 under WSL2, yosys 0.52, nextpnr-ice40 0.9, Icarus Verilog 12.0, 27 Dec 2026.

| Top | Simulation | SB_LUT4 | Flip-flops | Logic cells of 5280 | Block RAM of 30 | nextpnr Fmax | icetime Fmax |
|---|---|---|---|---|---|---|---|
| `top_blink` | pass | 35 | 33 | 41 | 0 | 71.79 MHz | 72.84 MHz |
| `top_uart` | pass | 96 | 71 | 146 | 0 | 39.64 MHz | 40.06 MHz |
| `top_soc` (seed 1) | pass | 3224 | 1040 | 3921 | 26 | 12.43 MHz | 11.91 MHz |

The simulations check the source Verilog, not the placed netlist. `rv32_core` and the UART are the files in [riscv/rtl](../../riscv/rtl/) and [rtl](../../rtl/).
