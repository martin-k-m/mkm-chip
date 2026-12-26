// ##[1:3] : one to three clocks later
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n == 5 |-> ##[1:3] n == 9)  `FIRED;
    must_hold: assert property (@(posedge clk) n == 5 |-> ##[1:3] n == 8)  `FALSE;
endmodule
