#!/usr/bin/env python3
"""Talk to the board's small computer in simulation. No board is needed.

    python3 try.py "type something"
    python3 try.py "type something" --speed 8    # the sender is 8 % too fast

It simulates top_soc (the RV32I core, its RAM and the UART) with Icarus Verilog.
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIT_NS = 1e9 / 115200
SOURCES = ["tb_try.v", "soc_top.v", "../../riscv/fpga/soc.v", "../../rtl/uart_tx.v", "../../rtl/uart_rx.v"] + [
    f"../../riscv/rtl/rv32_{name}.v" for name in ("core", "alu", "decode", "regfile", "csr")]


def run(command):
    try:
        done = subprocess.run(command, cwd=HERE, capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit(f"{command[0]} is not installed. Ubuntu: sudo apt install iverilog. macOS: brew install icarus-verilog")
    if done.returncode:
        sys.exit(done.stdout + done.stderr)
    return done.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("text", nargs="?", default="hello", help="1 to 64 plain ASCII characters")
    parser.add_argument("--speed", type=float, default=0, metavar="PERCENT",
                        help="how much faster than 115200 baud you send; negative is slower")
    args = parser.parse_args()
    if not (0 < len(args.text) <= 64 and args.text.isascii() and args.text.isprintable()):
        sys.exit("The text must be 1 to 64 plain ASCII characters.")
    if not -50 <= args.speed <= 50:
        sys.exit("--speed must be between -50 and 50.")

    (HERE / "build").mkdir(exist_ok=True)
    run(["iverilog", "-g2012", "-Wno-timescale", "-s", "tb_try", "-o", "build/tb_try", *SOURCES])
    out = run(["vvp", "-n", "build/tb_try", f"+text={args.text}",
               f"+bit_ns={BIT_NS / (1 + args.speed / 100):.3f}"])

    before, after, red = bytearray(), bytearray(), False
    received = before
    for line in out.splitlines():
        if line.startswith("BYTE "):
            received.append(int(line.split()[1]) if line.split()[1].isdigit() else ord("?"))
        elif line == "SENT":
            received = after
        elif line.startswith("LED "):
            red = line.endswith("1")
    print("The computer says when it starts:\n")
    print(before.decode("ascii", "replace"))
    reply = "".join(chr(b) if 32 <= b < 127 else "." for b in after)   # no control codes on the terminal
    print(f"\nYou send:      {args.text}")
    print(f"It sends back: {reply}")
    if reply != args.text.upper():
        print("\nThat is not your text in capitals: bytes were misread or lost.")
    if red:
        print("The red LED is on: the computer stopped on a fault.")


if __name__ == "__main__":
    main()
