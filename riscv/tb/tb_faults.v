// Runs a small program on the small computer (fpga/soc.v) for 3 ms and prints what
// comes out of its pins: the bytes on the serial line, and the two LEDs at the end.
// It sends one byte, "a", after 100 us. tools/soc.py judges.
`timescale 1ns/1ps
module tb_faults;
    parameter PROGRAM = "";
    localparam real BIT = 1.0e9 / 115200.0;
    reg  clk = 0, line_in = 1;
    wire line_out, ledg_n, ledr_n;
    always #41.667 clk = ~clk;
    soc #(.PROGRAM(PROGRAM)) dut (.clk(clk), .btn_n(1'b1), .uart_rx(line_in), .uart_tx(line_out),
                                  .ledg_n(ledg_n), .ledr_n(ledr_n));
    reg [7:0] byte_in, value = "a";
    integer   i, k;
    initial #5000 forever begin
        @(negedge line_out);
        #(BIT / 2);
        for (i = 0; i < 8; i = i + 1) #(BIT) byte_in[i] = line_out;
        #(BIT) $display("RX %h", byte_in);
    end
    initial begin
        #100_000 line_in = 0; #(BIT);
        for (k = 0; k < 8; k = k + 1) begin line_in = value[k]; #(BIT); end
        line_in = 1;
        #2_900_000 $display("LEDS green=%b red=%b", !ledg_n, !ledr_n);
        $finish;
    end
endmodule
