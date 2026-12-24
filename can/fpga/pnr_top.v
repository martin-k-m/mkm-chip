// pnr_top: can_node between registers, to measure its clock speed with place and route. Not a design for a board.
//
// can_node has over 200 pins and the UP5K package has 39. So the inputs come from a shift register and the outputs go to
// one, as registers of a CPU would do it. Every path of the node then starts and ends at a flip-flop and is timed.
//   FIXED = 0   all bit timing inputs can change, as with registers
//   FIXED = 1   500 kbit/s from 12 MHz: 1 + 18 + 5 quanta of one clock, jump width 4
module pnr_top #(parameter FIXED = 0) (
    input  wire clk,
    input  wire rst_n,
    input  wire rx,
    output wire tx,
    input  wire si,
    input  wire shift,
    output wire so
);
    localparam integer IN = 120, OUT = 128;

    reg             rst;
    reg  [IN-1:0]   in;
    reg  [OUT-1:0]  out;
    wire [OUT-1:0]  now;
    wire [7:0]      brp;
    wire [4:0]      tseg1;
    wire [3:0]      tseg2;
    wire [1:0]      sjw;
    wire            valid, recover, ext, rtr;
    wire [28:0]     id;
    wire [3:0]      dlc;
    wire [63:0]     data;

    assign {brp, tseg1, tseg2, sjw, valid, recover, id, ext, rtr, dlc, data} = in;
    assign so = out[OUT-1];

    always @(posedge clk) begin
        rst <= ~rst_n;
        if (shift) in <= {in[IN-2:0], si};
        out <= shift ? {out[OUT-2:0], 1'b0} : now;
    end

    can_node node (
        .clk(clk), .rst(rst), .cfg_quiet(1'b0), .rx(rx), .tx(tx), .recover(recover),
        .cfg_brp(FIXED ? 8'd0 : brp), .cfg_tseg1(FIXED ? 5'd17 : tseg1), .cfg_tseg2(FIXED ? 4'd4 : tseg2), .cfg_sjw(FIXED ? 2'd3 : sjw),
        .tx_valid(valid), .tx_id(id), .tx_ext(ext), .tx_rtr(rtr), .tx_dlc(dlc), .tx_data(data),
        .tx_ready(now[0]), .tx_done(now[1]), .tx_acked(now[2]), .tx_lost(now[3]), .tx_err(now[4]),
        .rx_valid(now[5]), .rx_id(now[34:6]), .rx_ext(now[35]), .rx_rtr(now[36]), .rx_dlc(now[40:37]), .rx_data(now[127:64]),
        .rx_err(now[41]), .rx_err_code(now[44:42]), .tec(now[53:45]), .rec(now[61:54]), .passive(now[62]), .bus_off(now[63]));
endmodule
