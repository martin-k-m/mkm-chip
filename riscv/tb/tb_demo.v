// The testbench of `make demo`: fpga/soc.v runs sw/soc/hello.c, then gets one
// byte to echo. Times are simulated, with a 12 MHz clock. Prints
//   RX <hex> <ns>   a byte out of uart_tx, and when its start bit began
//   SENT <ns>       when the start bit of the byte for the echo began
//   CORE ...        counters of the core, from reset to the store that turns the
//                   LED on after the greeting. Not with -DGATES: the netlist has
//                   no such names inside. Compile the source with -DTRACE.
`timescale 1ns/1ps
module tb_demo;
    localparam real BIT = 1.0e9 / 115200.0;

    reg  clk = 0, btn_n = 1, line_in = 1;
    wire line_out, ledg_n, ledr_n;
    always #41.667 clk = ~clk;

`ifdef GATES
    soc dut (.clk(clk), .btn_n(btn_n), .uart_rx(line_in), .uart_tx(line_out),
             .ledg_n(ledg_n), .ledr_n(ledr_n));
`else
    soc #(.PROGRAM("build/soc/hello.hex")) dut (
        .clk(clk), .btn_n(btn_n), .uart_rx(line_in), .uart_tx(line_out),
        .ledg_n(ledg_n), .ledr_n(ledr_n));

    integer clocks = 0, instructions = 0, stalls = 0, flushes = 0, waits = 0, jumps = 0, right = 0;
    reg     counting = 1;
    always @(posedge clk) if (counting && dut.rst === 1'b0) begin
        clocks = clocks + 1;
        if (dut.core.freeze) waits = waits + 1;                        // only the serial port waits here
        if (dut.core.stall && !dut.core.freeze) stalls = stalls + 1;
        if (dut.core.redirect) flushes = flushes + 1;
        if (dut.core.ex_go && dut.core.ex_ctl && !dut.core.trap) begin
            jumps = jumps + 1;
            if (!dut.core.mispredict) right = right + 1;
        end
        if (dut.core.t_valid) begin
            instructions = instructions + 1;
            if (dut.core.t_wstrb != 0 && dut.core.t_addr == 32'h1000_0008) begin
                counting = 0;
                $display("CORE clocks=%0d instructions=%0d stalls=%0d flushes=%0d waits=%0d jumps=%0d right=%0d",
                         clocks, instructions, stalls, flushes, waits, jumps, right);
            end
        end
    end
`endif

    reg [7:0] byte_in, last = 0;
    real      began;
    integer   i, received = 0, prompt_at = 0;
    initial #5000 forever begin              // after the reset of the design
        @(negedge line_out);
        began = $realtime;
        #(BIT / 2) if (line_out !== 1'b0) $display("BAD start bit");
        for (i = 0; i < 8; i = i + 1) #(BIT) byte_in[i] = line_out;
        #(BIT) if (line_out !== 1'b1) $display("BAD stop bit");
        $display("RX %h %0.0f", byte_in, began);
        received = received + 1;
        if (last == ">" && byte_in == " ") prompt_at = received;
        last = byte_in;
    end

    integer k;
    reg [7:0] value = "a";
    initial begin
        wait (prompt_at != 0);
        #(BIT * 25);                         // the program is now waiting for input
        $display("SENT %0.0f", $realtime);
        line_in = 0; #(BIT);
        for (k = 0; k < 8; k = k + 1) begin line_in = value[k]; #(BIT); end
        line_in = 1;
        wait (received == prompt_at + 1);
        #(BIT * 2);
        $display("DONE");
        $finish;
    end
    initial #40_000_000 begin $display("TIMEOUT"); $finish; end
endmodule
