// assert property with a clock and a plain condition
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n != 5)   `FIRED;
    must_hold: assert property (@(posedge clk) n < 200)  `FALSE;
endmodule
