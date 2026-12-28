#!/usr/bin/env python3
"""Talk to the iCEBreaker over its USB serial port, 115200 baud, 8N1.

  host.py PORT echo      top_uart: send all 256 byte values, check the echo
  host.py PORT soc       top_soc: read the greeting, then send text to the core
  host.py PORT pattern   send 0x55 for 30 s, to measure the bit time

PORT is the board's second serial port: /dev/ttyUSB1 on Linux, or a COM port
on Windows. Needs pyserial (Ubuntu: python3-serial).
"""
import sys
import time

import serial

GREETING = ("Hello from RV32I\nprimes: 2 3 5 7 11 13 17 19 23 29 31 37 41 43 47 53 59\n> ").encode()


def ask(port, data):
    """Send data and return what comes back, at most as many bytes."""
    port.reset_input_buffer()
    port.write(data)
    return port.read(len(data))


def echo(port):
    sent = bytes(range(256))
    got = ask(port, sent)
    if got == sent:
        print("PASS: 256 of 256 bytes came back, in order")
        return 0
    first = next((i for i, (a, b) in enumerate(zip(sent, got)) if a != b), len(got))
    print(f"FAIL: {len(got)} bytes came back, first difference at byte {first}")
    return 1


def soc(port):
    port.reset_input_buffer()
    input("Press Enter here, then press the board's user button once. ")
    print("Waiting up to 30 seconds for the greeting.")
    port.timeout = 30
    got = port.read_until(b"\n> ")
    port.timeout = 3
    print(got.decode("ascii", "replace"))
    greeted = got.endswith(GREETING)
    print("PASS: greeting" if greeted else "FAIL: the greeting is wrong or missing")
    answer = ask(port, b"hello, core")
    print(f"sent b'hello, core', got {answer!r}")
    echoed = answer == b"HELLO, CORE"
    print("PASS: upper case echo" if echoed else "FAIL: expected b'HELLO, CORE'")
    return 0 if greeted and echoed else 1


def pattern(port):
    print("Sending 0x55 for 30 seconds. Ctrl-C stops.")
    end = time.monotonic() + 30
    while time.monotonic() < end:
        port.write(b"U" * 64)
        port.read(port.in_waiting)
        time.sleep(0.02)
    return 0


def main():
    modes = {"echo": echo, "soc": soc, "pattern": pattern}
    if len(sys.argv) != 3 or sys.argv[2] not in modes:
        print(__doc__)
        return 2
    with serial.Serial(sys.argv[1], 115200, timeout=3) as port:
        return modes[sys.argv[2]](port)


if __name__ == "__main__":
    sys.exit(main())
