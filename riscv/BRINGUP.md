# Put it on a real FPGA

**Nothing on this page has been run on a board.** CI simulates the netlist, places and routes it and packs the bitstream. Prices were read on 23 December 2026 and change; shipping and tax are not included.

## Buy

| Qty | Part | About | Where the price was seen |
|---|---|---|---|
| 1 | iCEBreaker FPGA V1.1b (iCE40 UP5K) | $79.95 or €79.95; the US shop showed sold out | [1BitSquared](https://1bitsquared.de/products/icebreaker), [Mouser](https://www.mouser.com/en/ProductDetail/1BitSquared/ICEBREAKER-V1_1?qs=%2BXxaIXUDbq3OxJgd6252Ow%3D%3D) |
| 1 | USB-C data cable | not checked | |

No wiring: power, flashing and the serial port all go over that one cable. Cheaper UP5K boards exist, but their pins differ from `fpga/icebreaker.pcf` and none was tried.

The pin file was written for version 1.0. Its pins match the V1.1a schematic. The V1.1b schematic was not found, so compare the clock, serial, button and LED pins with the board's documents before you flash.

## Get the bitstream and flash it

Once, on the Mac:

```sh
brew install openfpgaloader
```

The RISC-V compiler that `make setup` fetches is for Linux only, so take the bitstream that CI built:

From the repository root:

```sh
gh run list --workflow riscv --branch <your branch>
gh run download <run id> -n bitstream -D bitstream
```

Then, from `riscv/`:

```sh
make flash BIN=../bitstream/soc.bin
```

On Linux, after `make setup` and `pip install -r fpga/requirements.txt`, `make bitstream flash` does it all.

## 30-minute checklist

| Min | Do | Good | If not |
|---|---|---|---|
| 0 to 5 | Plug in the board as it came | its demo runs, two `/dev/cu.usbserial-*` ports appear | try another cable |
| 5 to 10 | Download the bitstream | `bitstream/soc.bin` exists | the CI run of your commit must be green |
| 10 to 15 | `make flash BIN=...` | it ends without an error | run `openFPGALoader -b ice40_generic --detect -f` and keep the output |
| 15 to 20 | `screen <second port> 115200`, then press the user button | `Hello from RV32I`, the primes up to 59, `>`, green LED on | try the other port; check the button pin reads 1 when not pressed |
| 20 to 25 | Type `abc` | `ABC` | `?` means a bad stop bit: check the speed is 115200 |
| 25 to 30 | Save the terminal text, a photo and the commit hash | you have proof | |

Leave `screen` with Ctrl-A, then K.

## What you may say afterwards

"A five-stage RV32I core I can explain, running a C program on an iCE40 UP5K at 12 MHz." Not the 13.1 MHz: that stays a tool estimate unless you raise the board clock and test it. The reset button does not reload the RAM.
