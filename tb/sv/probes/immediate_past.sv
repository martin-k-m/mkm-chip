// $past inside a clocked immediate assert
`include "probe.svh"
module probe (input clk);
    `COUNTER
    always @(posedge clk) if (n > 2) begin
        `MUST_FAIL assert (n == $past(n))         `FIRED;
        `MUST_HOLD assert (n == $past(n) + 8'd1)  `FALSE;
    end
endmodule
