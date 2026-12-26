// cover property: FIRED means that the case was seen
`include "probe.svh"
module probe (input clk);
    `COUNTER
`ifdef YOSYS
    seen:  cover property (@(posedge clk) n == 5);
`else
    seen:  cover property (@(posedge clk) n == 5)    $display("FIRED");
    never: cover property (@(posedge clk) n == 200)  $display("FALSE");
`endif
endmodule
