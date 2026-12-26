// immediate assert in a clocked block
`include "probe.svh"
module probe (input clk);
    `COUNTER
    always @(posedge clk) begin
        `MUST_FAIL assert (n != 5)   `FIRED;
        `MUST_HOLD assert (n < 200)  `FALSE;
    end
endmodule
