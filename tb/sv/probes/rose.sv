// $rose in a property (n[2] goes from 0 to 1 at 4, 12, 20)
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) $rose(n[2]) |-> n[2:0] == 5)  `FIRED;
    must_hold: assert property (@(posedge clk) $rose(n[2]) |-> n[2:0] == 4)  `FALSE;
endmodule
