// disable iff: no check while the condition is true
`include "probe.svh"
module probe (input clk);
    `COUNTER
    wire rst = n < 8;
    must_fail: assert property (@(posedge clk) disable iff (rst) n != 12)  `FIRED;
    must_hold: assert property (@(posedge clk) disable iff (rst) n != 5)   `FALSE;
endmodule
