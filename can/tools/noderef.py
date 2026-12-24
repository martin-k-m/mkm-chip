"""A CAN node in Python, one step for each bit, as a reference for the whole Verilog node.

Written from the Bosch CAN Specification 2.0, Part B, and Part A where it says more: chapter 3.2 (frames), 5 (when a message is valid),
7 (errors) and 8 (fault confinement, in faultref.py). It has no state machine. A node is one Python
generator that reads like the text: send the start bit, then the id, then wait for the ACK. It gives the
level that it drives for the next bit and gets back what it read. The bits of a frame to send come from
mkm-can's encoder.

All nodes step together, so there are no clocks, no delays and no resync here. can_btl has its own tests.

Where the text leaves something open, this file and the Verilog choose the same, on purpose:
  - An error-passive node that has just sent does not join a frame that starts in its third pause bit.
    It receives. The text gives it 8 more bits to wait, and calls it a receiver if another node starts.
  - A bit error inside an active error flag or an overload flag starts a new error flag at the next bit and counts
    8 once, by rule 4 or 5, not once more by rule 1 or 3.
  - The frame stays in the buffer over a bus-off.
"""
import canref
import compare
from faultref import Counters, Event


class Error(Exception):
    """An error at the last bit. The node must send an error flag from the next bit on."""

    def __init__(self, kind, **facts):
        super().__init__(kind)
        self.kind, self.facts = kind, facts


class Overload(Exception):
    pass


class Off(Exception):
    pass


class Node:
    def __init__(self, frame=None, tec=0, rec=0, recover=0, confine=True):
        self.frame = frame                       # the request, until it was sent
        self.counters = Counters(tec, rec)
        self.recover, self.confine = recover, confine
        self.tx = False                          # the role
        self.event = Event(0)                    # for the counters, from the last bit
        self.events = []                         # (bit number, what, frame)
        self.at = 0
        self.where = "idle"                      # only for statistics and to place wrong bits
        self.run = self.life()
        self.out = next(self.run)

    def step(self, read):
        """The bit that this node read. Returns what the testbench logs for this bit: the state before it."""
        c = self.counters
        line = (read, self.out, int(self.tx), c.tec, c.rec, int(c.passive), int(c.off))
        self.out = self.run.send(read)
        self.at += 1
        return line

    # ---------------------------------------------------------------- helpers

    def tell(self, what, frame=None):
        self.events.append((self.at, what, frame))

    def count(self, what, **facts):
        if self.confine:
            self.counters.step(Event(int(self.tx), what, **facts))
            if self.counters.off:
                raise Off

    @property
    def passive(self):
        return self.confine and self.counters.passive

    # ------------------------------------------------------------- the node

    def life(self):
        ready = False                            # a dominant bit was read that is a start bit
        while True:
            try:
                if not ready:
                    yield from self.idle()
                yield from self.whole_frame()
                ready = yield from self.pause()
                continue
            except (Error, Overload) as problem:
                trouble = problem
            except Off:
                trouble = None
            while True:                          # error and overload frames can follow each other
                try:
                    if trouble is None:
                        yield from self.off()
                        ready = False
                    else:
                        yield from self.signal(trouble)
                        ready = yield from self.pause()
                    break
                except (Error, Overload) as problem:
                    trouble = problem
                except Off:
                    trouble = None

    def idle(self):
        self.where, self.tx = "idle", False
        while True:
            own = self.frame is not None
            read = yield 0 if own else 1
            if own and read:
                self.tx = True
                raise Error("bit")
            if not read:
                self.tx = own
                return

    def pause(self):
        """Intermission and, for an error-passive transmitter, suspend transmission. True: a frame has started."""
        for bit in (1, 2, 3):
            self.where = f"pause {bit}"
            read = yield 1
            if not read:
                if bit < 3:
                    raise Overload
                self.tx = self.frame is not None and not (self.tx and self.passive)
                return True
        if self.tx and self.passive:
            for _ in range(8):
                self.where = "suspend"
                read = yield 1
                if not read:
                    self.tx = False
                    return True
        return False

    def off(self):
        self.where, self.tx = "off", False
        while self.counters.off:
            read = yield 1
            self.counters.step(Event(0), read, self.recover)

    # ---------------------------------------------------- one frame, from the first id bit

    def whole_frame(self):
        """The start bit was read. As a transmitter this node sends its frame, and it always receives."""
        self.where = "frame"
        mine = canref.build(self.frame, 0) if self.tx else None
        rtr_at = 32 if self.tx and self.frame[1] else 12     # the last bit of arbitration, stuff bits not counted
        wire = [0]                               # what was read, stuff bits included
        raw, last, run = [0], 0, 1               # without them

        def bit(stuffed=True):
            """The next bit of the frame. Gives its value, or None if it was a stuff bit."""
            nonlocal last, run
            send = mine[len(wire)] if self.tx else 1
            read = yield send
            wire.append(read)
            is_stuff = stuffed and run == 5
            if self.tx and send != read:
                if send == 1 and is_stuff and len(raw) <= rtr_at:     # "located before the RTR bit" (Part A)
                    raise Error("stuff", arb_stuff=1)
                if send == 1 and not is_stuff and len(raw) <= rtr_at:
                    self.tx = False
                    self.tell("lost")
                else:
                    raise Error("bit")
            if is_stuff:
                if read == last:
                    raise Error("stuff")
                last, run = read, 1
                return None
            if stuffed:
                last, run = read, run + 1 if read == last else 1
                raw.append(read)
            return read

        def take(count):
            value = 0
            while count:
                read = yield from bit()
                if read is not None:
                    value, count = 2 * value + read, count - 1
            return value

        ident = yield from take(11)
        rtr = yield from take(1)
        ext = yield from take(1)
        if ext:                                  # the bit before was SRR
            low = yield from take(18)
            ident = ident << 18 | low
            rtr = yield from take(1)
            yield from take(1)                   # r1
        yield from take(1)                       # r0
        dlc = yield from take(4)
        data = []
        for _ in range(0 if rtr else min(dlc, 8)):
            byte = yield from take(8)
            data.append(byte)
        want = canref.crc15(raw)
        good = (yield from take(15)) == want
        if run == 5:                             # a stuff bit after the last CRC bit
            yield from bit()

        self.where = "crc delimiter"
        if (yield from bit(False)) == 0:
            raise Error("form")
        self.where = "ack"
        if self.tx:
            read = yield 1
            wire.append(read)
            if read:
                raise Error("ack", no_ack=1)
        else:
            read = yield 0 if good else 1
            if good and read:
                raise Error("bit")
            if good:
                self.count("ok")                 # rule 8 ends here, not at the end of the frame
        self.where = "ack delimiter"
        read = yield 1
        if not good:
            raise Error("crc")
        if not read:
            raise Error("bit" if self.tx else "form")
        for i in range(1, 8):
            self.where = f"end of frame {i}"
            read = yield 1
            if not read:
                if i == 7 and not self.tx:
                    raise Overload               # the frame is good. The dominant bit still needs an answer
                raise Error("bit" if self.tx else "form")
            if i == 6 and not self.tx:
                self.tell("ok", compare.expected_frame((ident, ext, rtr, dlc, data)))
        if self.tx:
            self.tell("sent", "1")
            self.frame = None
            self.count("ok")

    # ---------------------------------------------------- error and overload frames

    def signal(self, trouble):
        """The flag, then the delimiter of 8 recessive bits."""
        is_error = isinstance(trouble, Error)
        passive = is_error and self.passive      # the state before this error counts
        if is_error:
            self.tell(("stopped: " if self.tx else "") + trouble.kind)
            self.count("error", **trouble.facts)
        if passive:
            equal, last = 0, None
            while equal < 6:                     # 6 equal bits, whatever they are
                self.where = "passive flag"
                read = yield 1
                equal, last = equal + 1 if read == last else 1, read
                if not read:
                    self.count("dom_passive")
        else:
            for _ in range(6):
                self.where = "error flag" if is_error else "overload flag"
                read = yield 0
                if read:
                    raise Error("bit", in_flag=1)
        dominant = 0
        while True:
            self.where = "after the flag"
            read = yield 1
            if read:
                break
            dominant += 1
            if dominant == 1 and is_error:
                self.count("dom_first")
            if dominant % 8 == 0:
                self.count("dom_eight")
        for i in range(2, 9):
            self.where = f"delimiter {i}"
            read = yield 1
            if not read:
                if i == 8:
                    raise Overload
                raise Error("form")


def play(nodes, bits, wrong=lambda k, nodes, wire: (0, 0, 0), dumb=lambda k, nodes: (0, 0, 0)):
    """Run the nodes on one wire. A node that is off the bus is None.

    wrong() says for each bit which nodes read it wrong, dumb() whose transmitter is broken: that node
    cannot pull the bus low. Returns the log lines, the flips and the broken bits of each node, and the wire.
    """
    lines, flips, broken, wire = [[] for _ in nodes], [[] for _ in nodes], [[] for _ in nodes], []
    k = 0
    while k < bits(k, nodes):
        silent = dumb(k, nodes)
        level = min([1] + [node.out for node, quiet in zip(nodes, silent) if node and not quiet])
        flip = wrong(k, nodes, level)
        wire.append(level)
        for n, node in enumerate(nodes):
            flips[n].append(flip[n] if node else 0)
            broken[n].append(silent[n])
            if node:
                lines[n].append(node.step(level ^ flip[n]))
        k += 1
    return lines, flips, broken, wire
