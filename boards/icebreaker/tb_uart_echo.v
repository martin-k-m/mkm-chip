// Simulation of top_uart: all 256 byte values back to back, sent at exactly
// 115200 baud, as the PC would. Every one must come back, in order.
`timescale 1ns/1ps
module tb_uart_echo;
    localparam real BIT = 1.0e9 / 115200.0;
    reg clk = 0, btn_n = 1, line_in = 1;
    wire line_out, ledg_n, ledr_n;
    wire [1:0] probe;
    always #41.667 clk = ~clk;
    top_uart dut (.clk(clk), .btn_n(btn_n), .uart_rx(line_in), .uart_tx(line_out),
                  .ledg_n(ledg_n), .ledr_n(ledr_n), .probe(probe));
    integer errors = 0, got = 0, i, k, j;
    reg [7:0] b;
    initial #20000 forever begin
        @(negedge line_out);
        #(BIT / 2) if (line_out !== 1'b0) errors = errors + 1;
        for (i = 0; i < 8; i = i + 1) #(BIT) b[i] = line_out;
        #(BIT) if (line_out !== 1'b1) errors = errors + 1;
        if (b !== got[7:0]) errors = errors + 1;
        got = got + 1;
    end
    initial begin
        #20000;                                        // past reset
        for (j = 0; j < 256; j = j + 1) begin
            line_in = 0; #(BIT);
            for (k = 0; k < 8; k = k + 1) begin line_in = j[k]; #(BIT); end
            line_in = 1; #(BIT);
        end
        #(BIT * 30);
        if (got != 256 || errors != 0 || ledr_n !== 1'b1) begin
            $display("FAIL uart echo: %0d bytes, %0d errors, ledr_n=%b", got, errors, ledr_n);
            $finish(1);
        end
        $display("PASS uart echo: 256 of 256 bytes back, in order");
        $finish;
    end
endmodule
