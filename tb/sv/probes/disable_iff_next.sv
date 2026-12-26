// disable iff with |=> : an attempt that began in reset is dropped (n is 7, then 8)
`include "probe.svh"
module probe (input clk);
    `COUNTER
    wire rst = n < 8;
    must_fail: assert property (@(posedge clk) disable iff (rst) n == 12 |=> n == 0)  `FIRED;
    must_hold: assert property (@(posedge clk) disable iff (rst) n == 7  |=> n == 0)  `FALSE;
endmodule
