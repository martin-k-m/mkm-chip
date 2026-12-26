// bind: put a checker into a module without editing it
`include "probe.svh"
module probe (input clk);
    `COUNTER
endmodule
module checks (input clk, input [7:0] n);
    always @(posedge clk) begin
        `MUST_FAIL assert (n != 5)   `FIRED;
        `MUST_HOLD assert (n < 200)  `FALSE;
    end
endmodule
bind probe checks c (.clk(clk), .n(n));
module unused;
endmodule
