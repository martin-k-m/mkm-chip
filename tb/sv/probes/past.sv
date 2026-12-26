// $past in a property
`include "probe.svh"
module probe (input clk);
    `COUNTER
    must_fail: assert property (@(posedge clk) n > 5 |-> n == $past(n, 2))         `FIRED;
    must_hold: assert property (@(posedge clk) n > 5 |-> n == $past(n, 2) + 8'd2)  `FALSE;
endmodule
