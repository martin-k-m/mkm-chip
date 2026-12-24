// can_node: bit timing, transmitter and receiver on one bus. This is the block that
// a later milestone connects to the RISC-V SoC.
//
// tx and rx are the two logic pins of a CAN transceiver. rx shows the whole bus, so it
// also shows what this node sends. While it sends, the node keeps its own bit clock,
// does not acknowledge, and reports nothing on the receive side.
//
// The cfg_* inputs set the bit timing, see can_btl. Hold them while the node is out of reset.
module can_node (
    input  wire        clk,
    input  wire        rst,
    input  wire [7:0]  cfg_brp,
    input  wire [4:0]  cfg_tseg1,
    input  wire [3:0]  cfg_tseg2,
    input  wire [1:0]  cfg_sjw,
    input  wire        rx,
    output wire        tx,

    input  wire        tx_valid,
    output wire        tx_ready,
    input  wire [28:0] tx_id,
    input  wire        tx_ext,
    input  wire        tx_rtr,
    input  wire [3:0]  tx_dlc,
    input  wire [63:0] tx_data,
    output wire        tx_done,
    output wire        tx_acked,

    output wire        rx_valid,
    output wire [28:0] rx_id,
    output wire        rx_ext,
    output wire        rx_rtr,
    output wire [3:0]  rx_dlc,
    output wire [63:0] rx_data,
    output wire        rx_err,
    output wire [1:0]  rx_err_code
);
    wire bit_start, sample, bit_val, bus_idle, hard_en, sending, line, ack, good, bad;

    assign tx       = line & ~ack;
    assign rx_valid = good & ~sending;
    assign rx_err   = bad & ~sending;

    can_btl u_btl (
        .clk(clk), .rst(rst), .cfg_brp(cfg_brp), .cfg_tseg1(cfg_tseg1), .cfg_tseg2(cfg_tseg2),
        .cfg_sjw(cfg_sjw), .rx(rx), .sync_en(~sending & ~ack), .hard_en(hard_en),
        .bit_start(bit_start), .sample(sample), .bit_val(bit_val));

    can_tx u_tx (
        .clk(clk), .rst(rst), .bit_start(bit_start), .sample(sample), .bit_val(bit_val),
        .bus_idle(bus_idle), .tx_valid(tx_valid), .tx_ready(tx_ready), .tx_id(tx_id),
        .tx_ext(tx_ext), .tx_rtr(tx_rtr), .tx_dlc(tx_dlc), .tx_data(tx_data),
        .tx_done(tx_done), .tx_acked(tx_acked), .busy(sending), .line(line));

    can_rx u_rx (
        .clk(clk), .rst(rst), .bit_start(bit_start), .sample(sample), .bit_val(bit_val),
        .listen(sending), .bus_idle(bus_idle), .hard_en(hard_en), .ack(ack),
        .rx_valid(good), .rx_id(rx_id), .rx_ext(rx_ext), .rx_rtr(rx_rtr), .rx_dlc(rx_dlc),
        .rx_data(rx_data), .rx_err(bad), .rx_err_code(rx_err_code));
endmodule
