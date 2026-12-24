#!/usr/bin/env python3
"""Plant one bug at a time in a copy of rtl/ and see which comparison notices it.

  send     bits on the bus against mkm-can's encoder
  receive  bit strings, good and damaged, against the decoders
  loop     two copies of the same broken node talk to each other
  bus      three nodes with wrong bits and short spikes (bus.py)
  arbitration  two or three nodes that start together (bus.py)
  race     a request to send while another node starts a frame
The loop column shows why an outside reference is needed: a node that is wrong in the same
way on both sides understands itself.
"""
import collections
import multiprocessing
import os
import random
import shutil
import sys

import bus
import compare
from canref import BUILD, ROOT

SER, BSP, CRC, TIME, NODE = (f"rtl/{n}.v" for n in ("can_txser", "can_bsp", "can_crc15", "can_btl", "can_node"))

# (name, file, text that is there exactly once, replacement)
MUTANTS = [
    ("sender: stuffs after 6 bits", SER, "(run == 3'd5)", "(run == 3'd6)"),
    ("sender: stuff bit not counted in the next run", SER, "last  <= ~last;\n            run   <= 3'd1;", "last  <= ~last;\n            run   <= 3'd0;"),
    ("sender: no stuff bit after the last CRC bit", SER, "(run == 3'd5);", "(run == 3'd5) & (field != F_END);"),
    ("sender: SRR dominant", SER, "id[28:18], 1'b1, 1'b1", "id[28:18], 1'b0, 1'b1"),
    ("sender: r1 recessive", SER, "id[17:0], rtr, 1'b0, 1'b0", "id[17:0], rtr, 1'b1, 1'b0"),
    ("sender: remote frame carries data", SER, "~rtr & (dlc != 4'd0)", "(dlc != 4'd0)"),
    ("sender: length code above 8 not limited", SER, "dlc[3] ? 3'd7 : dlc[2:0] - 3'd1", "dlc[2:0] - 3'd1"),
    ("sender: data bytes swapped in pairs", SER, "{count[5:3], ~count[2:0]}", "{count[5:4], ~count[3], ~count[2:0]}"),
    ("sender: looks for the ACK one bit late", BSP,
     "if (is_tx) tx_acked <= ~bit_val;\n                    end\n                    S_ACK_DELIM: begin\n",
     "end\n                    S_ACK_DELIM: begin\n if (is_tx) tx_acked <= ~bit_val;\n"),
    ("sender: starts after 2 pause bits", BSP, "(state == S_IDLE) & pending",
     "((state == S_IDLE) | ((state == S_INTER) & field_end)) & pending"),
    ("both sides: CRC polynomial wrong in one bit", CRC, "15'h4599", "15'h4589"),
    ("both sides: end of frame one bit short", BSP, "count <= 6'd6;", "count <= 6'd5;"),
    ("receiver: stuff bits go into the CRC", BSP, "sample & stuffed & ~is_stuff", "sample & stuffed"),
    ("receiver: six equal bits accepted", BSP, "if (bit_val == last)\n", "if (1'b0)\n"),
    ("receiver: no stuff bit after the last CRC bit", BSP, "(stuffed | (state == S_CRC_DELIM))", "stuffed"),
    ("receiver: CRC not checked", BSP, "(crc == 15'd0)", "1'b1"),
    ("receiver: acknowledges a wrong CRC", BSP, "(state == S_ACK) & crc_ok;", "(state == S_ACK);"),
    ("receiver: ACK one bit late", BSP, "(state == S_ACK) & crc_ok;", "(state == S_ACK_DELIM) & crc_ok;"),
    ("receiver: CRC delimiter not checked", BSP, "if (!bit_val) fail(E_FORM);\n                        else          state", "if (1'b0) fail(E_FORM);\n                        else          state"),
    ("receiver: ACK delimiter not checked", BSP, "else if (!bit_val) fail(E_FORM);", ""),
    ("receiver: end of frame not checked", BSP,
     "end else if (!bit_val) begin\n                            fail(E_FORM);",
     "end else if (1'b0) begin\n                            fail(E_FORM);"),
    ("receiver: frame valid one bit too early", BSP, "(count == 6'd1) begin", "(count == 6'd2) begin"),
    ("receiver: remote frame waits for data", BSP, "(rx_rtr | (dlc_next == 4'd0)) ? S_CRC", "(dlc_next == 4'd0) ? S_CRC"),
    ("receiver: length code above 8 not limited", BSP, "rx_dlc[3] ? 3'd7 : rx_dlc[2:0] - 3'd1", "rx_dlc[2:0] - 3'd1"),
    ("receiver: data of the last frame stays", BSP, "            rx_id   <= 29'd0;\n            rx_data <= 64'd0;", "            rx_id   <= 29'd0;"),
    ("receiver: ready again at once after an error", BSP,
     "state       <= S_DELIM;\n            count       <= 6'd7;\n        end\n    endtask",
     "state       <= S_IDLE;\n            count       <= 6'd7;\n        end\n    endtask"),
    ("receiver: waits for 11 bits and the pause after an error", BSP,
     "state       <= S_DELIM;\n            count       <= 6'd7;\n        end\n    endtask",
     "state       <= S_DELIM;\n            count       <= 6'd10;\n        end\n    endtask"),
    ("receiver: no delimiter after a dominant last bit", BSP, "bit_val ? S_INTER : S_DELIM", "S_INTER"),
    ("receiver: start bit in the third pause bit missed", BSP, "else         start_of_frame;", "else         state <= S_WAIT;"),
    ("node: no sync while a request waits", NODE, ".driving(~tx)", ".driving(~tx | pending)"),
    ("node: acknowledges its own frame", BSP, "tx <= is_tx ? ser_bit : ~(send_start | send_ack);",
     "tx <= (is_tx ? ser_bit : ~send_start) & ~send_ack;"),
    ("node: follows its own edges", TIME, " & ~(driving & (q <= sp))", ""),
    ("arbitration: the loser goes on sending", BSP, "if (sent_1_read_0 & arbitration) begin", "if (1'b0) begin"),
    ("arbitration: the loser forgets its own frame", NODE, "(tx_done | tx_err)", "(tx_done | tx_err | tx_lost)"),
    ("arbitration: SRR and RTR do not count", BSP, "(state == S_ID_A) | (state == S_RTR_SRR)", "(state == S_ID_A)"),
    ("arbitration: IDE does not count", BSP, "| (state == S_IDE) |", "|"),
    ("arbitration: the second part of the id does not count", BSP, "(state == S_ID_B) | (state == S_RTR);", "(state == S_RTR);"),
    ("arbitration: RTR of an extended frame does not count", BSP, "(state == S_ID_B) | (state == S_RTR);", "(state == S_ID_B);"),
    ("arbitration: a wrong stuff bit counts as lost", BSP, "end else if (sample & is_stuff) begin",
     "end else if (sample & is_stuff & ~(sent_1_read_0 & arbitration)) begin"),
    ("arbitration: CRC not cleared before the next try", SER, ".clear(load)", ".clear(rst)"),
    ("late join: only with a start bit of its own", BSP, "<= pending;\n", "<= pending & own_start;\n"),
    ("late join: not in the third pause bit", BSP, "<= pending;\n", "<= pending & (state == S_IDLE);\n"),
    ("late join: sends a start bit first", BSP, "is_tx ? ser_bit :", "is_tx ? ser_bit & ~(state == S_ID_A & count == 6'd10) :"),
    ("bit error: sent recessive and read dominant is ignored", BSP, "(sent_1_read_0 & ~arbitration & (state != S_ACK))", "1'b0"),
    ("bit error: sent dominant and read recessive is ignored", BSP, "sent_0_read_1 | (", "("),
    ("timing: no hard sync", TIME, "edge_ & hard_en & (held != hold);", "1'b0;"),
    ("timing: late edges ignored", TIME, "late  = edge_ &", "late  = 1'b0 &"),
    ("timing: early edges ignored", TIME, "early = edge_ &", "early = 1'b0 &"),
    ("timing: early edges step the wrong way", TIME, "cur = q + jump;", "cur = q - jump;"),
    ("timing: more than one sync between two samples", TIME, "last_sample & ~synced", "last_sample"),
    ("timing: sync in a bit that was read dominant", TIME, "may   = last_sample & ~synced", "may   = ~synced"),
    ("timing: one flip-flop on the bus input", TIME, "sync1     <= sync0;", "sync1     <= rx;"),
]
# Simulation has no metastability, so this one cannot be seen here.
EXPECTED_MISS = {"timing: one flip-flop on the bus input"}

CHECKS = ("send", "receive", "loop", "race", "bus", "arbitration")


def run(exe, bus_exe, frames, strings, want):
    """Number of differences seen by each comparison."""
    stats = collections.Counter()
    return [len(compare.check_tx(exe, 16, frames, random.Random(1))),
            len(compare.check_rx(exe, 16, strings, want, random.Random(2), spread=0.0085)),
            len(compare.check_loop(exe, frames[:60])),
            len(compare.check_race(exe, 16, 60, random.Random(3), stats)),
            len(bus.check_turns(bus_exe, 16, 100, random.Random(4), stats))
            + len(bus.check_spikes(bus_exe, 16, 60, random.Random(5), stats))
            + len(bus.check_bit_errors(bus_exe, 16, 2, random.Random(6), stats)[1]),
            len(bus.check_arbitration(bus_exe, bus.SHORT, 200, random.Random(7), stats))]


def work():
    """The same frames and strings in every process."""
    rng = random.Random("mutants")
    frames = [compare.random_frame(rng, 10) for _ in range(300)]
    strings = compare.rx_vectors(rng, 300, 300, 150, 3, 100)
    want, problems = compare.check_references(strings, collections.Counter())
    compare.finish(problems)
    return frames, strings, want


def try_mutant(number):
    _, path, old, new = MUTANTS[number]
    copy = os.path.join(BUILD, f"mutant{number}")
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "rtl"), os.path.join(copy, "rtl"))
    with open(os.path.join(copy, path)) as f:
        text = f.read()
    if text.count(old) != 1:
        return text.count(old)
    with open(os.path.join(copy, path), "w") as f:
        f.write(text.replace(old, new))
    return run(compare.compile_tb(16, copy, f"mutant{number}_tb"),
               bus.compile_bus(bus.SHORT, copy, f"mutant{number}_bus"), *work())


def main():
    frames, strings, want = work()
    print(f"{len(frames)} frames to send, {len(strings)} bit strings to receive, 60 frames between two nodes, "
          "60 races, three nodes with wrong bits, 200 arbitrations")
    clean = run(compare.compile_tb(16), bus.compile_bus(bus.SHORT), frames, strings, want)
    print(f"{'the design as it is':60} {clean} differences", flush=True)
    if any(clean):
        sys.exit("mutants: the design itself fails")

    caught, only_outside, unexpected = 0, 0, []
    with multiprocessing.Pool() as pool:
        for (name, *_), counts in zip(MUTANTS, pool.imap(try_mutant, range(len(MUTANTS)))):
            if isinstance(counts, int):
                sys.exit(f"{name}: text found {counts} times")
            seen = "  ".join(f"{word}: {'caught' if n else '-     '}" for word, n in zip(CHECKS, counts))
            print(f"{name:60} {seen}", flush=True)
            caught += any(counts)
            only_outside += any(counts) and not counts[2]
            if any(counts) == (name in EXPECTED_MISS):
                unexpected.append(name)
    print(f"mutants: {caught} of {len(MUTANTS)} planted bugs caught, {len(EXPECTED_MISS)} cannot be seen in "
          f"simulation. {only_outside} of the caught bugs pass the loop, where the node only talks to a copy of itself")
    if unexpected:
        sys.exit(f"unexpected: {unexpected}")


if __name__ == "__main__":
    main()
