// |-> : the right side is checked on the same edge
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n == 5 |-> n == 6)  `FIRED;
    must_hold: assert property (@(posedge clk) n == 5 |-> n == 5)  `FALSE;
endmodule
