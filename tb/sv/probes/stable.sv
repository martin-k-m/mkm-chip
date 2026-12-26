// $stable in a property (n[7:1] changes on every second edge)
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n > 2 |-> $stable(n[7:1]))          `FIRED;
    must_hold: assert property (@(posedge clk) n > 2 && n[0] |-> $stable(n[7:1]))  `FALSE;
endmodule
