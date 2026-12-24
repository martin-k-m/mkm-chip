// can_node: bit timing, protocol and a frame buffer for sending, on one bus. This is the
// block that a later milestone connects to the RISC-V SoC.
//
// tx and rx are the two logic pins of a CAN transceiver. rx shows the whole bus, so it
// also shows what this node sends. For its own frames the node reports nothing on the
// receive side.
//
// To send: hold tx_valid until tx_ready is high. Then the frame is in the buffer and stays there
// until tx_done. The buffer holds one frame, and tx_ready is low while it is in use.
// When the node loses arbitration (tx_lost), it receives the other frame and then tries again by
// itself. The same holds after an error (tx_err) and when nobody acknowledges.
// A length code of 9 to 15 is sent as it is, with 8 data bytes, as CAN 2.0 allows.
//
// cfg_quiet is a test mode: no error flags, no need for an ACK, and the frame is dropped at tx_err.
// `recover` asks a node that is bus-off to come back, see can_fce. One clock is enough, at any time while bus_off is
// high. Before that it is ignored. Held high, the node always comes back by itself.
// The other cfg_* inputs set the bit timing, see can_btl. Hold them while the node is out of reset.
module can_node (
    input  wire        clk,
    input  wire        rst,
    input  wire [7:0]  cfg_brp,
    input  wire [4:0]  cfg_tseg1,
    input  wire [3:0]  cfg_tseg2,
    input  wire [1:0]  cfg_sjw,
    input  wire        cfg_quiet,
    input  wire        rx,
    output wire        tx,

    input  wire        tx_valid,
    output wire        tx_ready,
    input  wire [28:0] tx_id,       // standard frame: bits 10 to 0
    input  wire        tx_ext,
    input  wire        tx_rtr,
    input  wire [3:0]  tx_dlc,
    input  wire [63:0] tx_data,     // byte 0 (sent first) in bits 7 to 0
    output wire        tx_done,
    output wire        tx_acked,
    output wire        tx_lost,
    output wire        tx_err,

    output wire        rx_valid,
    output wire [28:0] rx_id,
    output wire        rx_ext,
    output wire        rx_rtr,
    output wire [3:0]  rx_dlc,
    output wire [63:0] rx_data,
    output wire        rx_err,
    output wire [2:0]  rx_err_code, // valid with rx_err and with tx_err

    input  wire        recover,
    output wire [8:0]  tec,         // transmit error counter
    output wire [7:0]  rec,         // receive error counter
    output wire        passive,     // error passive, also high in bus-off
    output wire        bus_off
);
    wire bit_start, sample, bit_val, hard_en, is_tx, ser_load, ser_next, ser_bit;

    wire fc_tx, fc_err, fc_in_flag, fc_no_ack, fc_arb_stuff, fc_dom_passive, fc_dom_first, fc_dom_eight, fc_ok;

    reg        pending;
    reg [28:0] id;
    reg        ext, rtr;
    reg [3:0]  dlc;
    reg [63:0] data;

    assign tx_ready = ~pending;

    always @(posedge clk) begin
        if (rst) begin
            pending <= 1'b0;
        end else if (tx_done | (tx_err & cfg_quiet)) begin
            pending <= 1'b0;
        end else if (tx_valid & tx_ready) begin
            pending <= 1'b1;
            {id, ext, rtr, dlc, data} <= {tx_id, tx_ext, tx_rtr, tx_dlc, tx_data};
        end
    end

    can_btl u_btl (
        .clk(clk), .rst(rst), .cfg_brp(cfg_brp), .cfg_tseg1(cfg_tseg1), .cfg_tseg2(cfg_tseg2),
        .cfg_sjw(cfg_sjw), .rx(rx), .driving(~tx), .hard_en(hard_en),
        .bit_start(bit_start), .sample(sample), .bit_val(bit_val));

    can_txser u_txser (
        .clk(clk), .rst(rst), .load(ser_load), .next(ser_next), .id(id), .ext(ext), .rtr(rtr),
        .dlc(dlc), .data(data), .bit_out(ser_bit));

    can_bsp u_bsp (
        .clk(clk), .rst(rst), .quiet(cfg_quiet), .passive(passive), .bus_off(bus_off), .bit_start(bit_start), .sample(sample), .bit_val(bit_val),
        .pending(pending), .ser_bit(ser_bit), .ser_load(ser_load), .ser_next(ser_next), .tx(tx),
        .is_tx(is_tx), .tx_done(tx_done), .tx_acked(tx_acked), .tx_lost(tx_lost),
        .tx_err(tx_err), .hard_en(hard_en),
        .rx_valid(rx_valid), .rx_id(rx_id), .rx_ext(rx_ext), .rx_rtr(rx_rtr), .rx_dlc(rx_dlc),
        .rx_data(rx_data), .rx_err(rx_err), .rx_err_code(rx_err_code),
        .fc_tx(fc_tx), .fc_err(fc_err), .fc_in_flag(fc_in_flag), .fc_no_ack(fc_no_ack), .fc_arb_stuff(fc_arb_stuff),
        .fc_dom_passive(fc_dom_passive), .fc_dom_first(fc_dom_first), .fc_dom_eight(fc_dom_eight), .fc_ok(fc_ok));

    can_fce u_fce (
        .clk(clk), .rst(rst), .sample(sample), .bit_val(bit_val), .is_tx(fc_tx), .err(fc_err),
        .in_flag(fc_in_flag), .no_ack(fc_no_ack), .arb_stuff(fc_arb_stuff), .dom_passive(fc_dom_passive),
        .dom_first(fc_dom_first), .dom_eight(fc_dom_eight), .ok(fc_ok), .recover(recover),
        .tec(tec), .rec(rec), .passive(passive), .bus_off(bus_off));
endmodule
