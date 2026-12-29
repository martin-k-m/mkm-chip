// The simulation behind try.py: the same top_soc as tb_soc_top.v, but the text
// and the sender's bit time come from the command line, and every byte the
// computer sends is printed. It checks nothing; tb_soc_top.v does the checking.
`timescale 1ns/1ps
module tb_try;
    localparam real BIT = 1.0e9 / 115200.0;
    localparam integer GREETING = 74;               // bytes hello.c sends first
    reg clk = 0, btn_n = 1, line_in = 1;
    wire line_out, ledg_n, ledr_n;
    wire [1:0] probe;
    always #41.667 clk = ~clk;
    top_soc dut (.clk(clk), .btn_n(btn_n), .uart_rx(line_in), .uart_tx(line_out),
                 .ledg_n(ledg_n), .ledr_n(ledr_n), .probe(probe));
    reg [8*64-1:0] text = 0;
    real send_bit;                                   // bit time of what is sent to it
    integer got = 0, i, j, k;
    reg [7:0] b;
    initial #5000 forever begin                      // receive at the right speed
        @(negedge line_out);
        #(BIT / 2);
        for (i = 0; i < 8; i = i + 1) #(BIT) b[i] = line_out;
        #(BIT);
        $display("BYTE %0d", b);
        got = got + 1;
    end
    task send(input [7:0] v);
        begin
            line_in = 0; #(send_bit);
            for (k = 0; k < 8; k = k + 1) begin line_in = v[k]; #(send_bit); end
            line_in = 1; #(send_bit);
        end
    endtask
    initial begin
        if (!$value$plusargs("text=%s", text)) text = "hello";
        if (!$value$plusargs("bit_ns=%f", send_bit)) send_bit = BIT;
        wait (got == GREETING);
        #(BIT * 30);
        $display("SENT");
        for (j = 63; j >= 0; j = j - 1) if (text[8*j +: 8] != 0) send(text[8*j +: 8]);
        #(BIT * 100);
        $display("LED %0d", !ledr_n);
        $finish(0);
    end
    initial #60_000_000 $fatal(1, "the computer did not finish its greeting (%0d bytes)", got);
endmodule
