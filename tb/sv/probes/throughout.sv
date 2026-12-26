// throughout: a condition holds during a whole sequence
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n == 5 |-> (n < 7)  throughout (##3 n == 8))  `FIRED;
    must_hold: assert property (@(posedge clk) n == 5 |-> (n < 9)  throughout (##3 n == 8))  `FALSE;
endmodule
