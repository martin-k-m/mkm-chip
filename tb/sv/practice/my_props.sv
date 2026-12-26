// Practice: three assertions about rtl/async_fifo.v that are not in fifo_sva.sv.
//
//   1. my_gray    On every wclk edge, wgray is the Gray code of wbin.
//                 (Gray code: the number XOR the number shifted right by one.)
//   2. my_empty   On rclk: when rempty goes from 0 to 1, a word was read on the edge
//                 before. Nothing else may make the FIFO empty, except a reset.
//   3. my_word    On rclk: a word that waits (rempty is 0) and is not taken (rinc is 0)
//                 is still there on the next edge, with the same rdata.
//
// Delete the lines between the two markers, write them yourself, then: make sva-practice
// Form:   name: assert property (@(posedge clock) disable iff (reset) ... ) else fail("name");
module my_props #(parameter int AW = 4) (
    input logic        wclk, wrst, winc, wfull,
    input logic [AW:0] wbin, wgray,
    input logic        rclk, rrst, rinc, rempty,
    input logic [7:0]  rdata
);
    import sva_log::*;

    // >>> your code
    my_gray: assert property (@(posedge wclk) disable iff (wrst)
        wgray == (wbin ^ (wbin >> 1)))
        else fail("my_gray");

    my_empty: assert property (@(posedge rclk) disable iff (rrst)
        $rose(rempty) |-> $past(rinc && !rempty))
        else fail("my_empty");

    my_word: assert property (@(posedge rclk) disable iff (rrst)
        !rempty && !rinc |=> !rempty && $stable(rdata))
        else fail("my_word");
    // <<< your code
endmodule

bind async_fifo my_props #(.AW(AW)) mine (.*);
