// Runs the whole small computer (fpga/soc.v) and listens to its serial line.
// It sees only the pins, so the same testbench runs the Verilog source and,
// with -DGATES, the netlist that yosys made for the iCE40.
//   prints "RX <hex>" for every byte that comes out of uart_tx
// The testbench keeps its own time: a 12 MHz clock for the design, and bits of
// exactly 1/115200 s on the wire. It makes no judgement about the text;
// tools/soc.py does that.
`timescale 1ns/1ps
module tb_soc;
    localparam real BIT = 1.0e9 / 115200.0;

    reg  clk = 0, btn_n = 1, line_in = 1;
    wire line_out, ledg_n, ledr_n;
    always #41.667 clk = ~clk;

`ifdef GATES
    soc dut (.clk(clk), .btn_n(btn_n), .uart_rx(line_in), .uart_tx(line_out),
             .ledg_n(ledg_n), .ledr_n(ledr_n));
`else
    parameter PREDICT = 1, LOAD_USE = 1, ALIGN_ADDER = 1, FORWARD = 1;
    soc #(.CLKS_PER_BIT(104), .PREDICT(PREDICT), .LOAD_USE(LOAD_USE), .ALIGN_ADDER(ALIGN_ADDER), .FORWARD(FORWARD),
          .PROGRAM("build/soc/hello.hex")) dut (
        .clk(clk), .btn_n(btn_n), .uart_rx(line_in), .uart_tx(line_out),
        .ledg_n(ledg_n), .ledr_n(ledr_n));
`endif

    // ---- listen ------------------------------------------------------------
    reg [7:0] byte_in, last = 0;
    integer   i, received = 0, prompts = 0;
    initial #5000 forever begin              // after the reset of the design
        @(negedge line_out);
        #(BIT / 2) if (line_out !== 1'b0) $display("BAD start bit");
        for (i = 0; i < 8; i = i + 1) #(BIT) byte_in[i] = line_out;
        #(BIT) if (line_out !== 1'b1) $display("BAD stop bit");
        $display("RX %h", byte_in);
        received = received + 1;
        if (last == ">" && byte_in == " ") prompts = prompts + 1;
        last = byte_in;
    end

    // ---- talk --------------------------------------------------------------
    integer k;
    task send(input [7:0] value, input stop);
        begin
            line_in = 0; #(BIT);
            for (k = 0; k < 8; k = k + 1) begin line_in = value[k]; #(BIT); end
            line_in = stop; #(BIT);
            line_in = 1;
        end
    endtask
    task quiet; #(BIT * 25); endtask         // long enough for two answers

    initial begin
        wait (prompts == 1);
        quiet;
        if (ledg_n !== 1'b0 || ledr_n !== 1'b1) $display("BAD LEDs after the greeting");
        send("r", 1); send("v", 1); send("3", 1); send("2", 1); send("z", 1);
        quiet;
        line_in = 0; #(BIT * 13);            // a break: no byte, one answer "?"
        line_in = 1;
        quiet;
        send("k", 0);                        // bad stop bit: "?", and the byte right behind it is fine
        send("{", 1);
        quiet;
        btn_n = 0; #20000 btn_n = 1;         // reset button
        #1000 if (ledg_n !== 1'b1) $display("BAD LED during reset");
        #(BIT * 30);                         // the greeting is on its way again
        send("a", 1); send("b", 1); send("c", 1);   // nobody reads: "a", "b" are lost
        wait (prompts == 2);
        quiet;
        $display("DONE received=%0d", received);
        $finish;
    end
    initial #60_000_000 begin $display("TIMEOUT received=%0d", received); $finish; end
endmodule
