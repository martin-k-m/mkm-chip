// assertions on two clocks that have nothing to do with each other
`include "probe.svh"
module probe (input clk);
    `COUNTER
    reg clk2 = 0;
`ifndef YOSYS
    always #7 clk2 = ~clk2;
`endif
    reg [7:0] m = 0;
    always @(posedge clk2) m <= m + 8'd1;
    a_ok:      assert property (@(posedge clk)  n == 3 |=> n == 4)  `FALSE;
    must_hold: assert property (@(posedge clk2) m == 3 |=> m == 4)  `FALSE;
    must_fail: assert property (@(posedge clk2) m == 3 |=> m == 3)  `FIRED;
endmodule
