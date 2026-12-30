#!/usr/bin/env python3
"""Two small computers of fpga/soc_can.v on one simulated CAN wire. The page is CAN.md.

  soc_can.py sim             messages of 5, 100, 600 and 4095 bytes there and back. Every frame on the wire
                             is decoded with mkm-can's C decoder and put together again in Python
  soc_can.py errors          the same with wrong bits, with a cut wire until bus-off, and with a frame that
                             arrives twice, and without a partner
  soc_can.py partner         only the part of `errors` where one computer is missing or goes away
  soc_can.py late            75 frames in a row to a program that is busy: with interrupts, and polling. Then an error
                             in the program, and a frame at every clock of chipcan_recv while the ring is full
  soc_can.py bugs            planted bugs in the Verilog around the CAN node and in the C driver
  soc_can.py gates           two copies of the netlist that yosys made for the iCE40
  soc_can.py timing [seeds]  place and route for the UP5K with nextpnr

Needs `make -C ../can deps` (mkm-can at the commit in can/Makefile) and the compiler of `make setup`.
Nothing here touches a real FPGA or a real bus.
"""
import functools
import json
import re
import statistics
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

import rv
import soc

CAN = rv.ROOT.parent / "can"
MKM_CAN = CAN / "deps/mkm-can"
OUT = rv.BUILD / "can"
TOP = rv.ROOT / "fpga/soc_can.v"
REGS = CAN / "rtl/can_regs.v"
NODE = [CAN / f"rtl/can_{n}.v" for n in ("crc15", "btl", "txser", "bsp", "fce", "node")]
SW = rv.ROOT / "sw/can"
DRIVER = SW / "chipcan.c"
LENGTHS = {"a": 5, "b": 100, "c": 600, "d": 4095, "e": 100}
BIT_NS, BLOCK, TRIES = 2000, 16, 8
ID_ASK, ID_ANSWER = 0x7E0, 0x7E8


def program(name, driver=DRIVER, source="two.c", flags=()):
    """Compile, and write the contents of the two memories. mkm-can's files are used as they are."""
    if not (MKM_CAN / "src/isotp.c").exists():
        raise SystemExit("mkm-can is missing: make -C ../can deps")
    sources = [rv.ROOT / "sw/crt0.S", SW / source, driver, SW / "mem.c", MKM_CAN / "src/isotp.c", MKM_CAN / "src/can.c"]
    elf = rv.build_elf(sources, OUT / f"{name}.elf", script=SW / "soc_can.ld",
                       flags=[*flags, "-std=c11", "-Os", "-Wall", "-Wextra", "-Werror", "-ffunction-sections", "-fdata-sections",
                              "-fno-tree-loop-distribute-patterns", "-Wl,--gc-sections", f"-I{MKM_CAN / 'include'}", f"-I{SW}"])
    words = elf.with_suffix(".hex").read_text().split()
    parts = []
    for part, content, size in (("text", words[:2048], 2048), ("data", words[2048:], 256)):
        assert len(content) <= size
        parts.append(OUT / f"{name}.{part}.hex")
        parts[-1].write_text("\n".join(content + ["00000000"] * (size - len(content))) + "\n")
    return parts


# ---- what must come out --------------------------------------------------------
def message(length):
    """The question that sw/can/two.c makes, written a second time."""
    x, out = length, bytearray()
    for _ in range(length):
        x ^= x << 13 & 0xffffffff
        x ^= x >> 17
        x ^= x << 5 & 0xffffffff
        out.append(x & 255)
    return bytes(out)


def inverted(data):
    return bytes(b ^ 0xff for b in data)


def frames_on(path):
    """The frames on the wire: (start in ns, end in ns, id, data). The levels become bits by their length
    alone, and mkm-can's decoder reads the bits."""
    sys.path.insert(0, str(CAN / "tools"))
    import canref
    edges = [(int(t), int(v)) for t, v in (line.split() for line in open(path)) if v in "01"]
    if edges and edges[0][1]:
        edges.pop(0)
    bits, starts = [], []
    for (t, v), (end, _) in zip(edges, edges[1:] + [(edges[-1][0] + 40 * BIT_NS, 0)]):
        count = round((end - t) / BIT_NS)
        for i in range(min(count, 40)):
            bits.append(v)
            starts.append(t + i * BIT_NS)
    found, at = [], 0
    while 0 in bits[at:at + 41]:
        at = bits.index(0, at)
        verdict, count, frame = canref.c_decode(bits[at:at + 160])
        if verdict != "ok":
            return found, f"a frame at {starts[at]} ns that mkm-can calls {verdict}"
        if bits[at + count - 9]:
            return found, f"nobody acknowledged the frame at {starts[at]} ns"
        found.append((starts[at], starts[at + count - 1] + BIT_NS, frame[0], bytes(frame[4]), frame[1:4]))
        at += count
    return found, None


def transfer(frames, sender, receiver, want, pause_ns=0):
    """Take one ISO-TP message from the front of `frames`. Judged by the text of ISO 15765-2 as mkm-can's header
    gives it, not by its code. Returns None, or what is wrong."""
    def take(ident):
        if not frames:
            raise ValueError("the wire is quiet too early")
        start, end, got, data, kind = frames.pop(0)
        if got != ident or kind != (0, 0, 8):
            raise ValueError(f"id {got:x} at {start} ns, expected {ident:x}")
        return start, end, data

    try:
        _, end, data = take(sender)
        if len(want) <= 7:
            good = data == bytes([len(want)]) + want + b"\xcc" * (7 - len(want))
            return None if good else f"single frame {data.hex()}"
        if data != bytes([0x10 | len(want) >> 8, len(want) & 255]) + want[:6]:
            return f"first frame {data.hex()}"
        got, number = want[:6], 0
        while len(got) < len(want):
            if number % BLOCK == 0:
                data = take(receiver)[2]
                if data != bytes([0x30, BLOCK, pause_ns // 1_000_000]) + b"\xcc" * 5:
                    return f"flow control {data.hex()}"
            start, new_end, data = take(sender)
            number += 1
            if data[0] != 0x20 | number & 15:
                return f"frame {number} has the number {data[0]:x}"
            if number % BLOCK != 1 and start - end < pause_ns:
                return f"only {start - end} ns before frame {number}"
            end = new_end
            got += data[1:]
        same = got == want + b"\xcc" * (len(got) - len(want))
        return None if same else "the bytes are not those of the message"
    except ValueError as e:
        return str(e)


# ---- simulate --------------------------------------------------------------------
def build(name, text, data, top=TOP, regs=REGS):
    out = OUT / f"sim-{name}"
    rv.run(["iverilog", "-g2012", "-Wno-timescale", "-s", "tb_two", "-o", out, f'-Ptb_two.TEXT="{text}"',
            f'-Ptb_two.DATA="{data}"', rv.ROOT / "tb/tb_two.v", top, *soc.SERIAL, *rv.RTL, *NODE, regs])
    return out


def listen_to(sim, *options):
    """Run once. Returns the log, the lines of A and of B, and the LEDs: green and red of A, then of B."""
    log = rv.run(["vvp", "-n", sim, *options])
    said = [re.findall(rf"^{who} (.*)", log, re.M) for who in "AB"]
    lit = re.search(r"^LEDS A green=(.) red=(.) B green=(.) red=(.)", log, re.M).groups()
    return log, said, "".join(lit)


def play(sim, letters, tries=None, asker=0, limit=1000, wire=None, map_test=False, **disturb):
    """Run once. Returns (what is wrong or None, the numbers of the SEEN line). `tries` is how often each message
    may be sent."""
    options = [f"+{k}={v}" for k, v in disturb.items()]
    if letters:
        options.append(f"+letters={letters}")
    if wire:
        options.append(f"+wire={wire}")
    log, said, lit = listen_to(sim, f"+limit={limit}", f"+asker={asker}", *options)
    seen = {k: int(v) for k, v in re.findall(r"(\S+)=(\d+)", (re.search(r"^SEEN.*", log, re.M) or [""])[0])}
    bad = re.findall(r"^(?:BAD|TIMEOUT).*", log, re.M)
    want = "0000" if not letters else "0010" if asker else "1000"      # the green LED of the one that asked
    if lit != want:
        bad.append(f"the LEDs are {lit}, not {want}")
    if map_test:
        if said != [["MCNT"], ["MCNT"]]:
            bad.append(f"the computers said {said}")
        return "; ".join(bad) or None, seen
    asks, answers = said[asker], said[1 - asker]
    if asks[:1] != ["ready"] or answers[:1] != ["ready"] or len(asks) != len(letters) + 1:
        bad.append(f"the computers said {said}")
    seen["tries"] = []
    for letter, line in zip(letters, asks[1:]):
        length = LENGTHS[letter]
        start = f"good {length:08x} {zlib.adler32(message(length)):08x} tries "
        found = re.fullmatch(re.escape(start) + r"([0-9a-f]{8}) bus-off ([0-9a-f]{8})", line)
        if not found or int(found[1], 16) > (tries or 1):
            bad.append(f"{letter}: {line!r}, expected {start!r} and at most {tries or 1}")
        else:
            seen["tries"].append(int(found[1], 16))
            seen["said off"] = int(found[2], 16)
        if f"took {length:08x} {zlib.adler32(message(length)):08x}" not in answers:
            bad.append(f"{letter}: the other side said {answers}")
    if wire and not bad:
        frames, wrong = frames_on(wire)
        seen["wire"], seen["ns"] = len(frames), frames[-1][1] - frames[0][0] if frames else 0
        ids = (ID_ASK, ID_ANSWER)
        for letter in letters:
            question = message(LENGTHS[letter])
            wrong = wrong or transfer(frames, *ids, question)
            wrong = wrong or transfer(frames, *ids[::-1], inverted(question), 2_000_000 if letter == "e" else 0)
        if wrong or frames:
            bad.append(f"on the wire: {wrong or f'{len(frames)} frames too many'}")
    return "; ".join(bad) or None, seen


def report(name, wrong, text=""):
    print(f"{name:54}{'FAIL ' + wrong if wrong else 'as expected' + text}", flush=True)
    return bool(wrong)


def sim():
    two, probe = build("two", *program("two")), build("map", *program("map", source="map.c"))
    wire = OUT / "wire"
    failed = report("memory map, from the inside", play(probe, "", map_test=True, limit=20)[0])
    for name, letters, asker in (("A asks: 5, 100, 600 bytes, 100 with pauses", "abce", 0), ("B asks: 100 bytes", "b", 1),
                                 ("A asks: 4095 bytes", "d", 0)):
        wrong, seen = play(two, letters, asker=asker, wire=wire)
        if not wrong and seen["errors"]:
            wrong = f"{seen['errors']} errors without a cause"
        failed |= report(name, wrong, wrong or f": {seen['wire']} frames in {seen['ns'] / 1e6:.1f} ms, all decoded from the wire, "
                                               f"at most {seen['fullest']} of 16 waited")
    return failed


def partner():
    """One computer is missing or goes away. The other one must say so and go on."""
    two = build("two", *program("two"))

    def line(word, length):
        return f"{word} {length:08x} {zlib.adler32(message(length)):08x}"

    end = r" tries ([0-9a-f]{8}) bus-off 00000000"
    # name, options, what A says, what B says, the LEDs, how many tries A may need
    cases = [
        ("100 bytes, B is not there", ("+letters=b", "+down=1", "+limit=400"),
         ["ready", line("FAIL", 100) + end], [], "0100", (TRIES, TRIES)),
        ("600 bytes, B goes away in the middle", ("+letters=c", "+down=1", "+after=40", "+limit=500"),
         ["ready", line("FAIL", 600) + end], ["ready"], "0100", (TRIES, TRIES)),
        ("100 bytes, B comes 60 ms late", ("+letters=b", "+down=1", "+ms=60", "+limit=400"),
         ["ready", line("good", 100) + end], ["ready", line("took", 100)], "1000", (2, TRIES)),
        ("A goes away during the answer, then asks again",
         ("+letters=cb", "+down=0", "+after=120", "+ms=60", "+limit=400"),
         ["ready", "ready", line("good", 100) + end], ["ready", line("gave up", 600), line("took", 100)], "1000", (1, 1)),
    ]
    failed = False
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for (name, _, *want, leds, (least, most)), (log, said, lit) in zip(
                cases, pool.map(lambda c: listen_to(two, *c[1]), cases)):
            good = lit == leds and "TIMEOUT" not in log and all(
                len(a) == len(b) and all(map(re.fullmatch, a, b)) for a, b in zip(want, said))
            tries = int(re.fullmatch(".*" + end, said[0][-1])[1], 16) if good else 0
            wrong = None if good and least <= tries <= most else f"{'no end, ' * ('TIMEOUT' in log)}said {said}, LEDs {lit}"
            failed |= report(name, wrong, f": tries {tries}")
    return failed


def errors():
    failed = partner()
    two = build("two", *program("two"))
    # Average distance of the wrong bits, when they end, seeds. A transmitter counts 8 up for a broken frame and 1
    # down for a good one. So with more than one broken frame in nine it ends in bus-off, if it goes on for long enough.
    # One wrong bit in 250 does that. But A does not send while it waits 20 ms for an answer that is lost. In 60 ms
    # the counter sometimes got only to 225 of 256, so it is 90.
    groups = [(2000, 1000, range(1, 5)), (700, 1000, range(1, 7)), (250, 90, range(1, 5))]
    with ThreadPoolExecutor(rv.JOBS) as pool:
        runs = [[pool.submit(play, two, "c", tries=8, limit=600, flip=every, calm=calm, seed=s) for s in seeds]
                for every, calm, seeds in groups]
        for (every, calm, seeds), jobs in zip(groups, runs):
            results = [j.result() for j in jobs]
            wrong = "; ".join(f"seed {s}: {r[0]}" for s, r in zip(seeds, results) if r[0]) or None
            good = [r[1] for r in results if not r[0]]
            if not wrong and not all(s["errors"] for s in good):
                wrong = "a run without an error at a sender"
            if not wrong and calm < 1000 and not all(s["bus-off"] for s in good):
                wrong = "a run without a bus-off"
            until = f" for {calm} ms" if calm < 1000 else ""
            failed |= report(f"600 bytes, 1 bit in {every} read wrong{until}, {len(seeds)} seeds", wrong,
                             f": {sum(s['flips'] for s in good)} wrong bits, {sum(s['errors'] for s in good)} frames broken off, "
                             f"{sum(s['bus-off'] for s in good)} times bus-off, tries {' '.join(str(n) for s in good for n in s['tries'])}")
    for at in (5, 40):
        wrong, seen = play(two, "c", tries=2, cut=at)
        if not wrong and (seen["bus-off"] < 1 or seen["said off"] != seen["bus-off"]):
            wrong = f"{seen['bus-off']} times bus-off, the program saw {seen['said off']}"
        failed |= report(f"600 bytes, the wire of A cut after {at} frames", wrong,
                         f": bus-off {seen.get('bus-off')} time, came back, tries {seen.get('tries')}")
    wrong, seen = play(two, "c", tries=2, twice=20)
    if not wrong and seen["tries"] != [2]:
        wrong = f"tries {seen['tries']}. The frame was to arrive twice and end the message"
    failed |= report("600 bytes, one frame arrives twice", wrong, ": ISO-TP gives the message up, the second try is good")
    return failed


def burst(sim):
    """sw/can/late.c: 75 frames in a row to B, which is busy. Returns (how many B counted, how many of them in order,
    does the hardware say that one was lost), or a text if something else is wrong."""
    log, said, lit = listen_to(sim, "+letters=s", "+limit=150")
    found = re.fullmatch(r"frames ([0-9a-f]{8}) in order ([0-9a-f]{8})( lost)?", said[1][-1]) if said[1] else None
    if "TIMEOUT" in log or not found or said[0][-1] != f"the other side got {found[2]}":
        return f"the computers said {said}"
    frames, good = int(found[1], 16), int(found[2], 16)
    if lit != ("1000" if good == 75 else "0100"):
        return f"the LEDs are {lit}"
    return frames, good, bool(found[3])


def fault(sim):
    """sw/can/fault.c: the program breaks its stack pointer and uses it. The red LED must light up, on both."""
    _, said, lit = listen_to(sim, "+limit=5")
    return None if lit == "0101" and said == [["ready"]] * 2 else f"the LEDs are {lit}, not 0101, the computers said {said}"


RING_CLOCKS = 600                                  # two calls of chipcan_recv take less


def ring(name, driver=DRIVER):
    """sw/can/ring.c with the CAN node replaced by tb/tb_ring.v, which lets frames appear in a chosen clock. The ring
    is full and the interrupt still on when the program begins to take frames out. Then two more come, once for
    every clock. Returns the clocks in which the program did not get all 66 frames in order."""
    text, data = program(name, driver=driver, source="ring.c")
    out = OUT / f"sim-{name}"
    rv.run(["iverilog", "-g2012", "-Wno-timescale", "-s", "tb_ring", "-o", out, f'-Ptb_ring.TEXT="{text}"', f'-Ptb_ring.DATA="{data}"',
            rv.ROOT / "tb/tb_ring.v", TOP, *soc.SERIAL, *rv.RTL])
    with ThreadPoolExecutor(rv.JOBS) as pool:
        logs = list(pool.map(lambda n: rv.run(["vvp", "-n", out, f"+at={n}"]), range(RING_CLOCKS)))
    # The last ones must come after the second call, or the sweep is too short.
    calls = [int(m[1]) if (m := re.search(r"^SECOND (\d+)", log, re.M)) else 0 for log in logs]
    assert not all("RING good" in log for log in logs) or 0 < max(calls) < RING_CLOCKS, f"{max(calls)} clocks for two calls"
    return [n for n, log in enumerate(logs) if "RING good" not in log]


def late():
    failed = report("a program with a broken stack pointer, interrupts on", fault(build("fault", *program("fault", source="fault.c"))),
                    ": red LED on both")
    bad = ring("ring")
    failed |= report("two frames at a full ring, at every clock", f"in {len(bad)} runs, clocks {bad[:5]}" if bad else None,
                     f": {RING_CLOCKS} runs, all 66 frames in order in each")
    for name, flags in (("with interrupts", ()), ("polling, as before", ("-DCHIPCAN_POLL",))):
        got = burst(build(f"late{len(flags)}", *program(f"late{len(flags)}", source="late.c", flags=flags)))
        if isinstance(got, str):
            wrong = got
        elif flags:                                # this one must lose frames, or the test shows nothing
            wrong = None if got[0] < 75 and got[2] else f"{got}: polling lost nothing"
        else:
            wrong = None if got == (75, 75, False) else str(got)
        failed |= report(f"75 frames while B prints for 22 ms, {name}", wrong,
                         wrong or f": {got[0]} arrived, {got[1]} of them in order{', the rest is lost' * got[2]}")
    return failed


# (name, file, old text, new text)
BUGS = [
    ("loads of CAN words get the serial port", "top", "from_can ? can_d : ", ""),
    ("the LEDs also listen to a CAN word", "top", "at_leds  = !is_ram && dmem_addr[5:2] == 4'd2", "at_leds  = !is_ram && dmem_addr[3:2] == 2'd2"),
    ("the serial port also listens to CAN words", "top", "at_data  = !is_ram && dmem_addr[5:2] == 4'd0", "at_data  = !is_ram && dmem_addr[3:2] == 2'd0"),
    ("a byte store writes a CAN word", "top", "at_can && (&dmem_wstrb)", "at_can && (|dmem_wstrb)"),
    ("a load also writes the CAN word", "top", "at_can && (&dmem_wstrb)", "at_can"),
    ("the big RAM is half as big", "top", "big_ram[dmem_addr[15:2]];", "big_ram[dmem_addr[14:2]];"),
    ("a store to the program changes a constant", "top", "is_ram && dmem_addr[15:13] == 3'd1", "is_ram && dmem_addr[15:14] == 2'd0"),
    ("more devices than there are", "top", ".IO_BITS(6)", ".IO_BITS(7)"),
    ("driver: the bytes of a word are turned around", "c", "d[0] | (uint32_t)d[1] << 8U | (uint32_t)d[2] << 16U | (uint32_t)d[3] << 24U",
     "d[3] | (uint32_t)d[2] << 8U | (uint32_t)d[1] << 16U | (uint32_t)d[0] << 24U"),
    ("driver: turned around in both directions", "c2", "", ""),
    ("driver: does not look whether there is room", "c", "if ((CAN->status & STATUS_TX_FREE) == 0U) {", "if (0) {"),
    ("driver: does not take the frame out", "c", "        CAN->status = COMMAND_RX_NEXT;\n", ""),
    ("driver: forgets a frame when there is no room", "c", "chipcan_send(&l->waiting) != CL_ERR_BUSY", "(chipcan_send(&l->waiting), true)"),
    ("driver: no pause between frames", "c", "tp->tx_stmin_ms == 0U ||", "true ||"),
    ("the interrupt line is not connected", "top", ".irq(can_irq),\n        .imem_req", ".irq(1'b0),\n        .imem_req"),
    ("driver: a full ring is written over", "late", "head - tail == CHIPCAN_RING", "false"),
    ("driver: stays off after the ring was full", "late", "    interrupts_on(); /*", "    /*"),
    ("driver: drops the frame that finds the ring full", "late", "            interrupts_off();\n            break;\n", "            CAN->status = COMMAND_RX_NEXT;\n            continue;\n"),
    ("driver: an error in the program is not reported", "fault", "\"j fault\\n\"", "\"nop\\n\""),
    ("driver: the trap entry uses the stack before it looks", "fault", "\"csrw mscratch, t0\\n\"", "\"csrw mscratch, t0\\n sw t1, -4(sp)\\n\""),
    ("driver: gives a place free before it has read it", "ring", "    unpack(f, ring[tail % CHIPCAN_RING].word);\n    tail = tail + 1U;\n",
     "    tail = tail + 1U;\n    unpack(f, ring[(tail - 1U) % CHIPCAN_RING].word);\n"),
    ("driver: does not leave bus-off", "c", "    CAN->status = COMMAND_RECOVER;\n", ""),
]


def try_bug(i, two, probe):
    """Plant one bug and run. Returns what the tests say."""
    name, where, old, new = BUGS[i]
    path = TOP if where == "top" else DRIVER
    source = path.read_text()
    changes = [(old, new)]
    if where == "c2":                              # both bugs hide each other from the two computers
        changes = [BUGS[i - 1][2:], ("f->data[4U * w + i] = (uint8_t)v;", "f->data[4U * w + 3U - i] = (uint8_t)v;")]
    for a, b in changes:
        assert source.count(a) == 1, f"{name}: the text to change must appear once"
        source = source.replace(a, b)
    broken = OUT / f"bug{i}{path.suffix}"
    broken.write_text(source)
    if where == "top":
        wrong = play(build(f"bug{i}m", *probe, top=broken), "", map_test=True, limit=5)[0]
        return wrong or play(build(f"bug{i}", *two, top=broken), "be", limit=150, wire=OUT / f"wire{i}")[0]
    if where == "fault":
        return fault(build(f"bug{i}", *program(f"bug{i}", driver=broken, source="fault.c")))
    if where == "ring":
        bad = ring(f"bug{i}", broken)
        return f"in {len(bad)} of {RING_CLOCKS} runs, clocks {bad[0]} to {bad[-1]}" if bad else None
    if where == "late":
        got = burst(build(f"bug{i}", *program(f"bug{i}", driver=broken, source="late.c")))
        return None if got == (75, 75, False) else f"frames, in order, lost: {got}"
    simulation = build(f"bug{i}", *program(f"bug{i}", driver=broken))
    wrong = play(simulation, "be", limit=150, wire=OUT / f"wire{i}")[0]
    return wrong or play(simulation, "b", limit=150, tries=2, cut=5)[0]


def bugs():
    two, probe = program("two"), program("map", source="map.c")
    missed = 0
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for bug, wrong in zip(BUGS, pool.map(lambda i: try_bug(i, two, probe), range(len(BUGS)))):
            missed += not wrong
            print(f"{bug[0]:50}{'caught: ' + wrong[:90] if wrong else 'MISSED'}", flush=True)
    print(f"planted bugs caught: {len(BUGS) - missed} of {len(BUGS)}")
    return bool(missed)


# ---- the iCE40 ---------------------------------------------------------------------
@functools.lru_cache(maxsize=None)
def synth(load_use=2):
    """Map to iCE40 cells. Returns the cell counts."""
    text, data = program("two")
    base = OUT / f"soc_can-{load_use}"
    top = rv.ROOT.parent
    files = " ".join(str(f.relative_to(top)) for f in [*rv.RTL, *soc.SERIAL, *NODE, REGS, TOP])
    rel = base.relative_to(top)
    # fsm_encoding: yosys 0.72 stops with a failed assertion when it takes the error code for a state machine.
    rv.run([soc.tool("yowasp-yosys"), "-q", "-p",
            f"read_verilog -defer -sv {files}; hierarchy -check -top soc_can -chparam LOAD_USE {load_use} "
            f'-chparam PROGRAM "{text.relative_to(top)}" -chparam CONSTANTS "{data.relative_to(top)}"; '
            f'setattr -set fsm_encoding "none" can_bsp/w:rx_err_code; '
            f"synth_ice40 -device u -spram -top soc_can -json {rel}.json; check -assert; "
            f"write_verilog -noattr {rel}.v; tee -q -o {rel}.stat stat -json"], cwd=top)
    cells = json.loads(base.with_suffix(".stat").read_text())["design"]["num_cells_by_type"]
    return {"lut4": cells["SB_LUT4"], "flip_flops": sum(n for t, n in cells.items() if "DFF" in t),
            "block_ram": cells["SB_RAM40_4K"], "spram": cells["SB_SPRAM256KA"]}


def gates():
    synth()
    share = soc.tool("yowasp-yosys").parent.parent
    models = next(share.glob("lib/python3*/site-packages/yowasp_yosys/share/ice40/cells_sim.v"))
    out = OUT / "sim-gates"
    rv.run(["iverilog", "-g2012", "-Wno-timescale", "-DGATES", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb_two", "-o", out,
            rv.ROOT / "tb/tb_two.v", OUT / "soc_can-2.v", models])
    wrong, seen = play(out, "b", wire=OUT / "wire-gates")
    return report("two iCE40 netlists: 100 bytes", wrong, f": {seen.get('wire')} frames, all decoded from the wire")


def place(load_use, seed):
    out = f"build/can/pnr-{load_use}-{seed}"
    rv.run([soc.tool("yowasp-nextpnr-ice40"), "-q", "--up5k", "--package", "sg48", "--freq", soc.MHZ, "--timing-allow-fail",
            "--seed", seed, "--json", f"build/can/soc_can-{load_use}.json", "--pcf", "fpga/icebreaker_can.pcf",
            "--asc", f"{out}.asc", "--report", f"{out}.json", "--log", f"{out}.log"], cwd=rv.ROOT)
    data = json.loads((rv.ROOT / f"{out}.json").read_text())
    (clock,) = data["fmax"].values()
    return clock["achieved"], data["utilization"]


def timing(seeds):
    rows = {}
    with ThreadPoolExecutor(rv.JOBS) as pool:
        for load_use in (2, 1):
            size = synth(load_use)
            runs = list(pool.map(lambda s: place(load_use, s), range(1, seeds + 1)))
            rows[load_use] = [f for f, _ in runs]
            used = {k: f"{v['used']} of {v['available']}" for k, v in runs[0][1].items()
                    if k in ("ICESTORM_LC", "ICESTORM_RAM", "ICESTORM_SPRAM")}
            fmax = rows[load_use]
            print(f"LOAD_USE = {load_use}: {size['lut4']} LUT4, {size['flip_flops']} flip-flops, logic cells {used['ICESTORM_LC']}, "
                  f"block RAM {used['ICESTORM_RAM']}, SPRAM {used['ICESTORM_SPRAM']}\n"
                  f"  {len(fmax)} seeds: median {statistics.median(fmax):.2f} MHz, {min(fmax):.2f} to {max(fmax):.2f}, "
                  f"{sum(f >= soc.MHZ for f in fmax)} reach {soc.MHZ} MHz")
    print("Estimates by nextpnr for an iCE40 UP5K. Nothing ran on a chip.")
    slow = [s + 1 for s, f in enumerate(rows[2]) if f < soc.MHZ]
    if slow:
        print(f"FAIL: seeds {slow} miss {soc.MHZ} MHz")
    return bool(slow)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    what = sys.argv[1] if len(sys.argv) > 1 else "sim"
    if what == "timing":
        sys.exit(timing(int(sys.argv[2]) if len(sys.argv) > 2 else 10))
    sys.exit({"sim": sim, "errors": errors, "partner": partner, "late": late, "bugs": bugs, "gates": gates}[what]())
