// Concurrent assertions for rtl/async_fifo.v. The `bind` at the end puts this module
// inside every async_fifo, so the design file has no test code in it.
//
// How to read one:   a |=> b     if a is true on a clock edge, b is true on the next edge
//                    a |-> b     if a is true on a clock edge, b is true on the same edge
//                    disable iff (wrst)     no check during reset
// The signals in the rule itself are read as they were just before the clock edge, so a
// register that changes on edge 5 is seen with its new value on edge 6. The condition of
// `disable iff` is different: it is not sampled, so a reset counts from the moment it rises.
module fifo_sva #(parameter int AW = 4) (
    input logic        wclk, wrst, winc, wfull,
    input logic [AW:0] wbin, wgray, rgray_cross,
    input logic        rclk, rrst, rinc, rempty,
    input logic [AW:0] rbin, rgray, wgray_cross
);
    import sva_log::*;
    localparam int DEPTH = 1 << AW;

    // The checker's own count of the words inside. It uses only the ports: a count that
    // used the design's pointers would go wrong together with them.
    int words_in = 0, words_out = 0, stored;
    always @(posedge wclk) words_in  <= wrst ? 0 : words_in  + int'(winc && !wfull);
    always @(posedge rclk) words_out <= rrst ? 0 : words_out + int'(rinc && !rempty);
    assign stored = words_in - words_out;

    // ---- write side ----------------------------------------------------------
    // Reset clears the flag and the pointer.
    w_reset: assert property (@(posedge wclk)
        wrst |=> !wfull && wbin == 0 && wgray == 0) else fail("w_reset");
    // No accepted write (not asked for, or full): the pointer does not move.
    w_hold: assert property (@(posedge wclk) disable iff (wrst)
        !(winc && !wfull) |=> $stable(wbin) && $stable(wgray)) else fail("w_hold");
    // An accepted write moves it by exactly one.
    w_step: assert property (@(posedge wclk) disable iff (wrst)
        winc && !wfull |=> wbin == $past(wbin) + 1'b1) else fail("w_step");
    // The wires that cross to the other clock change at most one bit at a time.
    w_one_bit: assert property (@(posedge wclk) disable iff (wrst)
        $onehot0(wgray_cross ^ $past(wgray_cross))) else fail("w_one_bit");
    // A write is never accepted when all DEPTH places are in use.
    w_no_overflow: assert property (@(posedge wclk) disable iff (wrst)
        winc && !wfull |-> stored < DEPTH) else fail("w_no_overflow");
    // Full may be late, but not stuck: if it is high on four edges in a row, there was
    // no room on the first of them. Four edges fit a synchronizer of two flip-flops.
    w_full_drops: assert property (@(posedge wclk) disable iff (wrst)
        wfull && $past(wfull, 1) && $past(wfull, 2) && $past(wfull, 3)
        |-> $past(stored, 3) >= DEPTH) else fail("w_full_drops");
    // Full never falls too early: the read pointer that made room was already on the wire
    // three edges ago. That is one edge for each flip-flop of the synchronizer and one for
    // the flag, so this checks "at least two flip-flops". It does not test that two are
    // enough. When the FIFO is full, wgray is the read pointer with its top two bits inverted.
    w_two_flops: assert property (@(posedge wclk) disable iff (wrst)
        $fell(wfull) |-> wgray != ($past(rgray_cross, 3) ^ {2'b11, {(AW-1){1'b0}}}))
        else fail("w_two_flops");

    // ---- read side: the same facts -------------------------------------------
    r_reset: assert property (@(posedge rclk)
        rrst |=> rempty && rbin == 0 && rgray == 0) else fail("r_reset");
    r_hold: assert property (@(posedge rclk) disable iff (rrst)
        !(rinc && !rempty) |=> $stable(rbin) && $stable(rgray)) else fail("r_hold");
    r_step: assert property (@(posedge rclk) disable iff (rrst)
        rinc && !rempty |=> rbin == $past(rbin) + 1'b1) else fail("r_step");
    r_one_bit: assert property (@(posedge rclk) disable iff (rrst)
        $onehot0(rgray_cross ^ $past(rgray_cross))) else fail("r_one_bit");
    r_no_underflow: assert property (@(posedge rclk) disable iff (rrst)
        rinc && !rempty |-> stored > 0) else fail("r_no_underflow");
    r_empty_drops: assert property (@(posedge rclk) disable iff (rrst)
        rempty && $past(rempty, 1) && $past(rempty, 2) && $past(rempty, 3)
        |-> $past(stored, 3) <= 0) else fail("r_empty_drops");
    r_two_flops: assert property (@(posedge rclk) disable iff (rrst)
        $fell(rempty) |-> rgray != $past(wgray_cross, 3)) else fail("r_two_flops");

    // ---- covers: the interesting cases did happen ------------------------------
    // An assertion with |-> or |=> says nothing while its left side is false. For every
    // such assertion above, one of these is hit only if its left side was true.
    c_write_reset:     cover property (@(posedge wclk) $rose(wrst) && wbin != 0)
                           hit("c_write_reset");
    c_last_place:      cover property (@(posedge wclk) !wrst && winc && !wfull && stored == DEPTH - 1)
                           hit("c_last_place");
    c_full_four_edges: cover property (@(posedge wclk) !wrst && wfull && $past(wfull, 1)
                           && $past(wfull, 2) && $past(wfull, 3))
                           hit("c_full_four_edges");
    c_write_refused:   cover property (@(posedge wclk) !wrst && winc && wfull)
                           hit("c_write_refused");
    c_full_drops:      cover property (@(posedge wclk) !wrst && $fell(wfull))
                           hit("c_full_drops");
    c_write_wraps:     cover property (@(posedge wclk) !wrst && winc && !wfull && &wbin)
                           hit("c_write_wraps");
    c_read_refused:    cover property (@(posedge rclk) !rrst && rinc && rempty)
                           hit("c_read_refused");
    c_empty_drops:     cover property (@(posedge rclk) !rrst && $fell(rempty))
                           hit("c_empty_drops");
    c_read_when_full:  cover property (@(posedge rclk) !rrst && rinc && !rempty && stored == DEPTH)
                           hit("c_read_when_full");
    c_last_word:       cover property (@(posedge rclk) !rrst && rinc && !rempty && stored == 1)
                           hit("c_last_word");
    c_empty_four_edges: cover property (@(posedge rclk) !rrst && rempty && $past(rempty, 1)
                           && $past(rempty, 2) && $past(rempty, 3))
                           hit("c_empty_four_edges");
    c_reset_with_data: cover property (@(posedge rclk) $rose(rrst) && !rempty)
                           hit("c_reset_with_data");
endmodule

bind async_fifo fifo_sva #(.AW(AW)) sva (.*);
