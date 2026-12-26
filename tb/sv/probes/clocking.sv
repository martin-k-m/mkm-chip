// clocking block: inputs sampled before the edge, outputs driven after it
`include "probe.svh"
module probe (input clk);
    `COUNTER
    reg [7:0] d = 0;
    clocking cb @(posedge clk);
        input  n;
        output d;
    endclocking
    initial begin
        repeat (5) @(cb);
        cb.d <= 8'd7;
        @(cb);
        if (d == 7) $display("FIRED"); else $display("FALSE");
        if (cb.n + 8'd1 != n)          $display("FALSE");
    end
endmodule
