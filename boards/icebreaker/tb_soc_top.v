// Simulation of top_soc: it must print the greeting of hello.c, then answer
// "hello, core" (what host.py sends, back to back) with "HELLO, CORE".
`timescale 1ns/1ps
module tb_soc_top;
    localparam real BIT = 1.0e9 / 115200.0;
    reg clk = 0, btn_n = 1, line_in = 1;
    wire line_out, ledg_n, ledr_n;
    wire [1:0] probe;
    always #41.667 clk = ~clk;
    top_soc dut (.clk(clk), .btn_n(btn_n), .uart_rx(line_in), .uart_tx(line_out),
                 .ledg_n(ledg_n), .ledr_n(ledr_n), .probe(probe));
    localparam integer N = 74 + 11;                 // greeting, then eleven answers
    reg [8*N-1:0] want = {"Hello from RV32I\nprimes: 2 3 5 7 11 13 17 19 23 29 31 37 41 43 47 53 59\n> ", "HELLO, CORE"};
    reg [8*11-1:0] text = "hello, core";
    integer errors = 0, got = 0, i, j, k;
    reg [7:0] b;
    initial #5000 forever begin
        @(negedge line_out);
        #(BIT / 2) if (line_out !== 1'b0) errors = errors + 1;
        for (i = 0; i < 8; i = i + 1) #(BIT) b[i] = line_out;
        #(BIT) if (line_out !== 1'b1) errors = errors + 1;
        if (got >= N || b !== want[8*(N-1-got) +: 8]) errors = errors + 1;
        got = got + 1;
    end
    task send(input [7:0] v);
        begin
            line_in = 0; #(BIT);
            for (k = 0; k < 8; k = k + 1) begin line_in = v[k]; #(BIT); end
            line_in = 1; #(BIT);
        end
    endtask
    initial begin
        wait (got == N - 11);
        #(BIT * 30);
        for (j = 0; j < 11; j = j + 1) send(text[8*(10-j) +: 8]);
        #(BIT * 30);
        if (got != N || errors != 0 || ledg_n !== 1'b0)
            $fatal(1, "FAIL soc: %0d bytes, %0d errors, ledg_n=%b", got, errors, ledg_n);
        $display("PASS soc: greeting from the RV32I core and \"hello, core\" -> \"HELLO, CORE\", %0d bytes", got);
        $finish(0);
    end
    initial #60_000_000 $fatal(1, "FAIL soc: timeout after %0d bytes", got);
endmodule
