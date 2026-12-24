"""The fault confinement rules of CAN as a table, one entry for each rule.

Source: Bosch CAN Specification 2.0 (1991), Part B, chapter 8, rules 1 to 12, and point 4 of the addendum
of 1997 (the receive counter need not go up any more once it is at 128). Written from that text,
not from the Verilog. can_fce is compared with it.

An event is what a node sees at one bit. Its fields:
  tx       the node is the transmitter of this frame (it stays that until the bus is idle again)
  what     "error"         an error was detected, so an error flag starts at the next bit
           "dom_passive"   a dominant bit inside the node's own passive error flag
           "dom_first"     the first bit after the node's own error flag is dominant
           "dom_eight"     8 dominant bits since the node's own flag ended, or 8 more
           "ok"            sent: end of frame reached. Received: up to the ACK bit, which was sent
           None            nothing
  in_flag  the error is a bit error inside an active error flag or an overload flag
  no_ack   the error is a missing ACK
  arb_stuff  the error is a stuff bit before the RTR bit, sent recessive and read dominant. "Before the RTR bit"
             is in Part A only. Part B says "during arbitration"
"""
import collections

Event = collections.namedtuple("Event", "tx what in_flag no_ack arb_stuff", defaults=(None, 0, 0, 0))

GROUPS, GROUP = 128, 11                          # rule 12


def rule1(c, e):
    if not e.tx and e.what == "error" and not e.in_flag:
        c.count_rec(1)


def rule2(c, e):
    if not e.tx and e.what == "dom_first":
        c.count_rec(8)


def rule3(c, e):
    if not e.tx:
        c.owed = False
        return
    if e.what == "error":
        c.owed = False
        if e.in_flag or e.arb_stuff:             # in_flag is rule 4. arb_stuff is exception 2
            return
        if e.no_ack and c.passive:               # exception 1: only if a dominant bit comes in the flag
            c.owed = True
            return
        c.tec += 8
    elif e.what == "dom_passive" and c.owed:
        c.owed = False
        c.tec += 8


def rule4(c, e):
    if e.tx and e.what == "error" and e.in_flag:
        c.tec += 8


def rule5(c, e):
    if not e.tx and e.what == "error" and e.in_flag:
        c.count_rec(8)


def rule6(c, e):
    if e.what == "dom_eight":
        if e.tx:
            c.tec += 8
        else:
            c.count_rec(8)


def rule7(c, e):
    if e.tx and e.what == "ok" and c.tec > 0:
        c.tec -= 1


def rule8(c, e):
    if not e.tx and e.what == "ok":
        if c.rec > 127:
            c.rec = 127                          # the rule allows 119 to 127. mkm-can takes 127 too
        elif c.rec > 0:
            c.rec -= 1


COUNTING = (rule1, rule2, rule3, rule4, rule5, rule6, rule7, rule8)


class Counters:
    def __init__(self, tec=0, rec=0):
        self.tec, self.rec, self.owed = tec, rec, False
        self.recovering, self.run, self.groups = False, 0, 0

    def count_rec(self, by):
        if self.rec < 128:                       # addendum, point 4
            self.rec += by

    @property
    def passive(self):                           # rules 9 and 11
        return self.tec >= 128 or self.rec >= 128

    @property
    def off(self):                               # rule 10
        return self.tec >= 256

    def step(self, event, bit=1, recover=0):
        """One bit on the bus. `bit` is what the node read, `recover` the wish of the software to come back."""
        if self.off:                             # rule 12
            if self.recovering:
                self.run = self.run + 1 if bit else 0
                if self.run == GROUP:
                    self.run = 0
                    self.groups += 1
                if self.groups == GROUPS:
                    self.__init__()
            elif recover:
                self.recovering = True
            return
        for rule in COUNTING:
            rule(self, event)
