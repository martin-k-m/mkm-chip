"""The two references that the Verilog is compared with.

1. mkm-can's C code (src/can.c, written earlier for another project and fetched at a pinned
   commit). Used as it is, through ctypes.
2. follow(): a small decoder in Python. It exists because mkm-can is stricter than CAN 2.0
   or different in a few places. follow() takes the CAN 2.0 view there and writes a note. Where it writes
   no note, both must agree. compare.py checks that.
"""
import collections
import ctypes
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPS = os.path.join(ROOT, "deps", "mkm-can")
BUILD = os.path.join(ROOT, "build")

EXT, RTR = 1, 2                                  # CAN_FLAG_EXT, CAN_FLAG_RTR
STATUS = {0: "ok", -4: "stuff", -5: "crc", -6: "form"}
TRUNCATED = -3
PAD = [1] * 40                                   # idle bus after a frame


class Frame(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("flags", ctypes.c_uint8), ("len", ctypes.c_uint8),
                ("data", ctypes.c_uint8 * 64)]


class Bits(ctypes.Structure):
    _fields_ = [("bits", ctypes.c_uint8 * 800), ("n", ctypes.c_size_t), ("arb_end", ctypes.c_size_t)]


def load():
    """Compile mkm-can's can.c and can_bus.c, unchanged, into a shared library."""
    os.makedirs(BUILD, exist_ok=True)
    path = os.path.join(BUILD, "libmkmcan.so")
    subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-I", os.path.join(DEPS, "include"),
                    os.path.join(DEPS, "src", "can.c"), os.path.join(DEPS, "src", "can_bus.c"), "-o", path], check=True)
    lib = ctypes.CDLL(path)
    lib.can_crc.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint]
    lib.can_crc.restype = ctypes.c_uint32
    lib.can_encode_bits.argtypes = [ctypes.POINTER(Frame), ctypes.c_bool, ctypes.POINTER(Bits)]
    lib.can_decode_bits.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(Frame),
                                    ctypes.POINTER(ctypes.c_bool)]
    lib.can_bus_init.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    lib.can_bus_add_node.argtypes = [ctypes.c_void_p, ctypes.c_bool]
    lib.can_bus_send.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(Frame)]
    lib.can_bus_recv.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(Frame)]
    lib.can_bus_step.argtypes = [ctypes.c_void_p]
    lib.can_bus_step.restype = ctypes.c_bool
    return lib


LIB = load()


# A frame here is a tuple: (id, ext, rtr, dlc, data bytes). Remote frames have no data bytes.

def to_c(frame):
    ident, ext, rtr, dlc, data = frame
    f = Frame(id=ident, flags=ext * EXT | rtr * RTR, len=dlc)
    for i, byte in enumerate(data):
        f.data[i] = byte
    return f


def from_c(f):
    rtr = (f.flags >> 1) & 1
    return f.id, f.flags & 1, rtr, f.len, () if rtr else tuple(f.data[:f.len])


def c_encode(frame, ack, arbitration_only=False):
    """The wire bits of a frame according to mkm-can, or only those up to the end of arbitration."""
    out = Bits()
    status = LIB.can_encode_bits(ctypes.byref(to_c(frame)), bool(ack), ctypes.byref(out))
    if status != 0:
        raise ValueError(f"mkm-can refuses to encode {frame}: {status}")
    return list(out.bits[:out.arb_end if arbitration_only else out.n])


def rtr_bit(frame):
    """The place of the RTR bit on the wire, the last bit of arbitration. A stuff bit may still follow."""
    wire, left, run = c_encode(frame, 0), 32 if frame[1] else 12, 1
    for i in range(1, len(wire)):
        if run == 5:
            run = 1
            continue
        run = run + 1 if wire[i] == wire[i - 1] else 1
        left -= 1
        if left == 0:
            return i


class Bus:
    """mkm-can's bus simulator: who wins arbitration, and what does everybody receive?"""

    def __init__(self, nodes):
        self.memory = ctypes.create_string_buffer(1 << 18)      # more than sizeof(can_bus_t)
        self.nodes = nodes
        self.waiting = collections.Counter()
        if LIB.can_bus_init(self.memory, 500_000) != 0:
            raise ValueError("can_bus_init")
        for n in range(nodes):
            if LIB.can_bus_add_node(self.memory, False) != n:
                raise ValueError("can_bus_add_node")

    def send(self, node, frame):
        if LIB.can_bus_send(self.memory, node, ctypes.byref(to_c(frame))) != 0:
            raise ValueError(f"can_bus_send refuses {frame}")
        self.waiting[node] += 1

    def step(self):
        """Play one frame. Returns (nodes that sent it, frame), or None if nobody had one."""
        if not LIB.can_bus_step(self.memory):
            return None
        received, f = {}, Frame()
        for n in range(self.nodes):
            if LIB.can_bus_recv(self.memory, n, ctypes.byref(f)) == 0:
                received[n] = from_c(f)
        senders = [n for n in range(self.nodes) if n not in received]
        if len(set(received.values())) != 1 or not all(self.waiting[n] for n in senders):
            raise ValueError(f"mkm-can's bus: unexpected {received}")
        for n in senders:
            self.waiting[n] -= 1
        return senders, next(iter(received.values()))


def c_decode(wire):
    """What mkm-can says about a wire that starts with a dominant bit: (verdict, bits read, frame).

    It wants the exact length of the frame, and a damaged frame can have another length
    than the one that was sent. So it gets 1 bit, 2 bits, 3 bits and so on, until it stops
    saying "too short". For a stuff error the last bit read is the bad one.
    """
    raw = bytes(wire + PAD)
    f = Frame()
    for n in range(1, len(raw) + 1):
        status = LIB.can_decode_bits(raw, n, ctypes.byref(f), None)
        if status != TRUNCATED:
            break
    verdict = STATUS.get(status, f"status {status}")
    if verdict != "ok":
        return verdict, n, None
    if f.flags & ~(EXT | RTR):
        return f"flags {f.flags}", n, None
    return verdict, n, from_c(f)


def crc15(bits):
    return LIB.can_crc(bytes(bits), len(bits), 15)


def number_bits(value, width):
    return [(value >> i) & 1 for i in reversed(range(width))]


def build(frame, ack, srr=1, r1=0, r0=0):
    """Wire bits with a free choice of the bits that mkm-can's encoder fixes, and length codes up to 15."""
    ident, ext, rtr, dlc, data = frame
    if ext:
        raw = [0] + number_bits(ident >> 18, 11) + [srr, 1] + number_bits(ident & 0x3FFFF, 18) + [rtr, r1, r0]
    else:
        raw = [0] + number_bits(ident, 11) + [rtr, 0, r0]
    raw += number_bits(dlc, 4)
    for byte in data:
        raw += number_bits(byte, 8)
    raw += number_bits(crc15(raw), 15)
    wire = []
    since = 0                                    # where the current run starts in wire
    for bit in raw:
        if wire and bit != wire[-1]:
            since = len(wire)
        wire.append(bit)
        if len(wire) - since == 5:
            since = len(wire)
            wire.append(1 - bit)
    return wire + [1, 0 if ack else 1, 1] + [1] * 7


class Bad(Exception):
    pass


def next_start(wire, at, delimiter):
    """The first bit where a dominant level is a start bit, if the pause begins at bit `at`.

    After an error or an overload the pause comes after a delimiter of 8 recessive bits. The pause
    has 3 bits. A dominant bit in the first two means overload, in the third it is a start bit.
    """
    while True:
        run = 0
        while delimiter and run < 8:
            run = run + 1 if wire[at] else 0
            at += 1
        if 0 not in wire[at:at + 2]:
            return at + 2
        at += wire[at:at + 2].index(0) + 1
        delimiter = True


def follow_all(line):
    """Every result a receiver must give for these bits, and the first bit where the next frame may start.

    There can be more than one result: damage can make a delimiter and a pause in the middle of
    a frame, and then the next dominant bit is a new start bit.
    """
    wire = line + PAD
    results, start = [], 0
    while 0 in wire[start:]:
        results.append(follow(wire, start))
        verdict, at = results[-1][:2]
        if verdict == "ok":                      # known one bit before the end of the frame
            start = next_start(wire, at + 2, delimiter=wire[at + 1] == 0)
        else:
            start = next_start(wire, at + 1, delimiter=True)
    return results, start


def follow(wire, start):
    """What a CAN 2.0 receiver must do with the first frame on this wire, idle at bit `start`.

    Returns (verdict, number of the bit where it is known, frame, ACK slot to drive or None, notes).
    """
    pos = wire.index(0, start)                   # recessive bits before that are still idle bus
    raw, notes, run, ack_at = [], [], [], None

    def unstuff():
        nonlocal pos, run
        if len(run) == 5:
            bit = wire[pos]
            pos += 1
            if bit == run[0]:
                raise Bad("stuff")
            run = [bit]

    def take(count):
        nonlocal pos, run
        value = 0
        for _ in range(count):
            unstuff()
            bit = wire[pos]
            pos += 1
            run = run + [bit] if run and run[0] == bit else [bit]
            raw.append(bit)
            value = 2 * value + bit
        return value

    def fixed():
        nonlocal pos
        pos += 1
        return wire[pos - 1]

    try:
        take(1)
        ident, rtr, ext = take(11), take(1), take(1)
        if ext:
            if rtr == 0:
                notes.append("SRR dominant")
            ident = ident << 18 | take(18)
            rtr = take(1)
            if take(1):
                notes.append("r1 recessive")
        if take(1):
            notes.append("r0 recessive")
        dlc = take(4)
        if dlc > 8:
            notes.append("length code 9 to 15")
        data = () if rtr else tuple(take(8) for _ in range(min(dlc, 8)))
        want = crc15(raw)
        good = take(15) == want
        unstuff()
        if fixed() == 0:                         # CRC delimiter
            if not good:
                notes.append("CRC and CRC delimiter both wrong")
            raise Bad("form")
        if good:
            ack_at = pos
        fixed()                                  # ACK slot: either value is fine for a receiver
        delimiter = fixed()
        if not good:
            raise Bad("crc")
        if delimiter == 0:
            raise Bad("form")
        for _ in range(6):                       # end of frame without its last bit
            if fixed() == 0:
                raise Bad("form")
        known_at = pos - 1
        if fixed() == 0:
            notes.append("last end-of-frame bit dominant")
        return "ok", known_at, (ident, ext, rtr, dlc, data), ack_at, notes
    except Bad as bad:
        return str(bad), pos - 1, None, ack_at, notes
