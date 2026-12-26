// a named sequence
`include "probe.svh"
module probe (input clk);
    `COUNTER
    sequence five_then_six;
        n == 5 ##1 n == 6;
    endsequence
    must_fail: assert property (@(posedge clk) five_then_six |-> n == 5)  `FIRED;
    must_hold: assert property (@(posedge clk) five_then_six |-> n == 6)  `FALSE;
endmodule
