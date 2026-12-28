// Simulation of top_blink with a short counter (LOW = 3), so it finishes at once.
`timescale 1ns/1ps
module tb_blink;
    reg clk = 0, btn_n = 1;
    wire ledg_n, ledr_n;
    wire [4:0] led;
    wire [1:0] probe;
    always #41.667 clk = ~clk;
    top_blink #(.LOW(3)) dut (.clk(clk), .btn_n(btn_n), .ledg_n(ledg_n), .ledr_n(ledr_n),
                             .led(led), .probe(probe));
    integer errors = 0, n = 0, flips = 0;
    reg last = 0;
    always @(negedge clk) begin
        if (probe[0] !== last) begin
            // after the first edge, one change every 6 clocks
            if (flips > 0 && n != 6) errors = errors + 1;
            flips = flips + 1; n = 0; last = probe[0];
        end
        n = n + 1;
    end
    reg [4:0] prev;
    initial begin
        repeat (4) @(negedge clk);
        repeat (40) begin
            prev = led;
            repeat (8) @(negedge clk);                 // 2^LOW clocks: one step
            if (led !== prev + 5'd1) errors = errors + 1;
        end
        if (ledr_n !== 1'b1) errors = errors + 1;
        btn_n = 0; repeat (5) @(negedge clk);
        if (led !== 0 || ledr_n !== 1'b0) errors = errors + 1;
        if (flips < 40) errors = errors + 1;
        // $fatal, not $finish(1): only $fatal gives vvp an exit status that stops make
        if (errors) $fatal(1, "FAIL blink: %0d errors", errors);
        $display("PASS blink: 40 steps in order, probe[0] changes every 6 clocks, button clears");
        $finish(0);
    end
endmodule
