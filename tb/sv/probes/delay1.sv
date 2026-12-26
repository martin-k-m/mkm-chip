// ##1 : one clock later, inside a sequence
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n == 5 |-> ##1 n == 5)  `FIRED;
    must_hold: assert property (@(posedge clk) n == 5 |-> ##1 n == 6)  `FALSE;
endmodule
