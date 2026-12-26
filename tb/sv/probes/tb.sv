// The clock for all probes: 30 edges, then END.
module tb;
    reg clk = 0;
    always #5 clk = ~clk;
    probe p (clk);
    initial begin #302 $display("END"); $finish; end
endmodule
