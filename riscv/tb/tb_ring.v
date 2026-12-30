// One small computer (fpga/soc_can.v) with a stand-in for the CAN node, to let a received frame appear in any
// clock. Everything else is real: the core, the memories and the driver. See ring() in tools/soc_can.py.
//   +at=N   two more frames come N clocks after the program wrote 1 to the first CAN word
// It prints RING good or RING bad, and in which clock after that write the program had two frames.
`timescale 1ns/1ps
module tb_ring;
    parameter TEXT = "", DATA = "";
    reg  clk = 0;
    always #5 clk = ~clk;
    wire green_n, red_n;
    soc_can #(.PROGRAM(TEXT), .CONSTANTS(DATA)) dut (
        .clk(clk), .btn_n(1'b1), .uart_rx(1'b1), .uart_tx(), .ledg_n(green_n), .ledr_n(red_n), .can_rx(1'b1), .can_tx());
    initial begin
        fork : either
            begin wait (green_n === 1'b0 || red_n === 1'b0); disable either; end
            begin repeat (60000) @(posedge clk); disable either; end
        join
        $display("RING %s", green_n === 1'b0 ? "good" : "bad");
        $finish;
    end
endmodule

// The ports and the answers to loads are those of can/rtl/can_regs.v. Frame n has the id 0x100 + n and the
// bytes n, n + 1, ... It is never full.
module can_regs (
    input  wire        clk, rst, write, read,
    input  wire [2:0]  addr,
    input  wire [31:0] wdata,
    output reg  [31:0] rdata,
    output reg         irq,
    input  wire        can_rx,
    output wire        can_tx
);
    integer    at, since = -1, came = 0, taken = 0;
    reg        on = 0;
    wire [7:0] n = taken;
    wire [7:0] n1 = n + 1, n2 = n + 2, n3 = n + 3, n4 = n + 4, n5 = n + 5, n6 = n + 6, n7 = n + 7;
    assign can_tx = 1'b1;
    initial if (!$value$plusargs("at=%d", at)) at = 0;
    always @(posedge clk) begin
        irq <= on && came != taken;
        if (since >= 0) since <= since + 1;
        if (since == at) came <= came + 2;
        if (write && addr == 3'd0 && wdata == 1) since <= 0;
        if (write && addr == 3'd0 && wdata == 2) $display("SECOND %0d", since);
        if (write && addr == 3'd4 && wdata[0] && came != taken) taken <= taken + 1;
        if (write && addr == 3'd5) begin
            on <= wdata[31];
            if (wdata[31] && !on) came <= 64;
        end
        if (read)
            case (addr)
                3'd0:    rdata <= 32'h100 + taken;
                3'd1:    rdata <= {n3, n2, n1, n};
                3'd2:    rdata <= {n7, n6, n5, n4};
                3'd3:    rdata <= 32'd8;
                3'd4:    rdata <= {29'd0, came != taken, 2'b11};
                default: rdata <= 32'd0;
            endcase
    end
endmodule
