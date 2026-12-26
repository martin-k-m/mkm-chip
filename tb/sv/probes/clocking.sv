// clocking block: an output driven at an edge must reach a flip-flop at the next edge
`include "probe.svh"
module probe (input clk);
    reg [7:0] d = 0, seen = 0;
    always @(posedge clk) seen <= d;             // the "design"
    clocking cb @(posedge clk);
        output d;
    endclocking
    initial begin
        repeat (5) @(cb);
        cb.d <= 8'd7;
        @(negedge clk);
        if (d != 7 || seen != 0) $display("FALSE");       // seen is 7 here: one edge too early
        @(negedge clk);
        if (seen == 7) $display("FIRED"); else $display("FALSE");
    end
endmodule
