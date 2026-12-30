// Only for the timing tool: the core alone, between registers. The core has about
// 170 ports and the chip has 39 pins, so the inputs come from a shift register and
// the outputs are folded into one pin. Every path that nextpnr can report as the
// slowest starts and ends at a flip-flop or a block RAM. This is no usable circuit.
`default_nettype none
module core_pins #(
    parameter integer PREDICT     = 1,
    parameter integer LOAD_USE    = 1,
    parameter integer ALIGN_ADDER = 1,
    parameter integer FORWARD     = 1
) (
    input  wire clk,
    input  wire rst_pin,
    input  wire in,
    output reg  out
);
    reg  [67:0]  feed;
    reg          rst;
    wire [101:0] seen;
    reg  [101:0] held;
    always @(posedge clk) begin
        rst  <= rst_pin;
        feed <= {feed[66:0], in};
        held <= seen;
        out  <= ^held;
    end

    rv32_core #(.PREDICT(PREDICT), .LOAD_USE(LOAD_USE), .ALIGN_ADDER(ALIGN_ADDER), .FORWARD(FORWARD)) core (
        .clk(clk), .rst(rst), .irq(1'b0),
        .imem_req(seen[0]), .imem_addr(seen[32:1]), .imem_ready(feed[0]),
        .imem_rvalid(feed[1]), .imem_rdata(feed[33:2]),
        .dmem_req(seen[33]), .dmem_addr(seen[65:34]), .dmem_wstrb(seen[69:66]),
        .dmem_wdata(seen[101:70]), .dmem_ready(feed[34]),
        .dmem_rvalid(feed[35]), .dmem_rdata(feed[67:36])
    );
endmodule
