// a named property with an argument
`include "probe.svh"
module probe (input clk);
    `COUNTER
    property is_not(v);
        @(posedge clk) n != v;
    endproperty
    must_fail: assert property (is_not(8'd5))    `FIRED;
    must_hold: assert property (is_not(8'd200))  `FALSE;
endmodule
