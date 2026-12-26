// s_eventually: must happen before the simulation ends (n stops near 30)
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n == 5 |-> s_eventually (n == 200))  `FIRED;
    must_hold: assert property (@(posedge clk) n == 5 |-> s_eventually (n == 20))   `FALSE;
endmodule
