// can_regs: the CAN node behind eight words of memory, for a processor. It can poll STATUS, or use `irq`.
//
// Words only. Reading never changes anything.
//
//   0x00  write TX_ID     bits 28 to 0 id (standard: 10 to 0), bit 30 remote, bit 31 extended
//   0x04  write TX_DATA0  bytes 0 to 3, byte 0 (first on the bus) in bits 7 to 0
//   0x08  write TX_DATA1  bytes 4 to 7
//   0x0c  write TX_SEND   bits 3 to 0 length code. This write sends the frame
//   0x00  read  RX_ID     the oldest received frame, laid out like the TX words
//   0x04  read  RX_DATA0  \.
//   0x08  read  RX_DATA1   > only valid while RX_FRAME is 1
//   0x0c  read  RX_LEN    /
//   0x10  read  STATUS    bit 0 TX_FREE   the four TX words may be written
//                         bit 1 TX_IDLE   every frame has left, nothing is on its way
//                         bit 2 RX_FRAME  a received frame is there
//                         bit 3 RX_LOST   a frame came while the buffer was full (stays)
//                         bit 4 PASSIVE   error passive, also 1 in bus-off
//                         bit 5 BUS_OFF
//                         bit 6 ENABLED
//   0x10  write COMMAND   bit 0 RX_NEXT      done with this frame, show the next one
//                         bit 1 CLEAR_LOST   RX_LOST is 0 again
//                         bit 2 CLEAR_ERROR  LAST_ERROR is 0 again
//                         bit 3 RECOVER      come back from bus-off, after 128 x 11 idle bits
//   0x14  both  SETUP     bits 7 to 0 BRP, 12 to 8 TSEG1, 19 to 16 TSEG2, 25 to 24 SJW, each minus 1
//                         (see can_btl), bit 31 ENABLE
//   0x18  read  ERRORS    bits 8 to 0 transmit error counter, 23 to 16 receive error counter,
//                         26 to 24 LAST_ERROR: 0 none, 1 bit, 2 stuff, 3 form, 4 CRC, 5 no ACK
//   0x1c  reads 0
//
// Sending. The TX words are a mailbox in front of the buffer of can_node. TX_SEND closes it
// until the node has taken the frame, and writes to a closed mailbox do nothing. So two frames
// can wait, and they leave in the order they were written. The node repeats a frame
// until it is out. It also keeps it over a bus-off. Only ENABLE = 0 takes a frame back.
//
// Receiving. 2**FIFO_BITS frames wait in one block RAM of four words per frame. If it is full, the new
// frame is lost and the old ones stay. There are no filters: software sees every frame.
// `irq` is RX_FRAME, one clock later. It stays 1 until RX_NEXT has taken the last frame out.
//
// ENABLE = 0 holds the node in reset, empties both sides and keeps the pin recessive. That is so
// from power-up on, before the first clock. The timing only changes while the node is off. One
// write may set the timing and switch it on.
// A load right behind the store that switches the node off can still see the old state.
`default_nettype none
module can_regs #(
    parameter integer FIFO_BITS = 4             // 16 frames
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        write,                   // one clock per access
    input  wire        read,
    input  wire [2:0]  addr,                    // the word: bits 4 to 2 of the address
    input  wire [31:0] wdata,
    output wire [31:0] rdata,                   // in the clock after `read`
    output reg         irq,
    input  wire        can_rx,
    output wire        can_tx
);
    reg        enable = 1'b0;                   // the start value matters, see above
    reg [7:0]  brp;
    reg [4:0]  tseg1;
    reg [3:0]  tseg2;
    reg [1:0]  sjw;
    wire       off     = rst | ~enable;
    wire       command = write & (addr == 3'd4);

    always @(posedge clk)
        if (rst) begin
            enable <= 1'b0;
            {sjw, tseg2, tseg1, brp} <= 19'd0;
        end else if (write & (addr == 3'd5)) begin
            enable <= wdata[31];
            if (!enable) {sjw, tseg2, tseg1, brp} <= {wdata[25:24], wdata[19:16], wdata[12:8], wdata[7:0]};
        end

    // ---- the node -----------------------------------------------------------
    wire        node_tx, node_ready, rx_valid, rx_ext, rx_rtr, rx_err, tx_err, passive, bus_off;
    wire [28:0] rx_id;
    wire [3:0]  rx_dlc;
    wire [63:0] rx_data;
    wire [2:0]  code;
    wire [8:0]  tec;
    wire [7:0]  rec;

    reg         waiting;                        // the mailbox is closed
    reg [31:0]  tx_id;                          // laid out like the word, bit 29 is not used
    reg [63:0]  tx_data;
    reg [3:0]   tx_dlc;

    can_node node (
        .clk(clk), .rst(off), .cfg_brp(brp), .cfg_tseg1(tseg1), .cfg_tseg2(tseg2), .cfg_sjw(sjw),
        .cfg_quiet(1'b0), .rx(can_rx), .tx(node_tx),
        .tx_valid(waiting), .tx_ready(node_ready), .tx_id(tx_id[28:0]), .tx_ext(tx_id[31]),
        .tx_rtr(tx_id[30]), .tx_dlc(tx_dlc), .tx_data(tx_data),
        .tx_done(), .tx_acked(), .tx_lost(), .tx_err(tx_err),
        .rx_valid(rx_valid), .rx_id(rx_id), .rx_ext(rx_ext), .rx_rtr(rx_rtr), .rx_dlc(rx_dlc),
        .rx_data(rx_data), .rx_err(rx_err), .rx_err_code(code),
        .recover(command & wdata[3]), .tec(tec), .rec(rec), .passive(passive), .bus_off(bus_off));

    assign can_tx = node_tx | ~enable;

    // ---- sending ------------------------------------------------------------
    always @(posedge clk)
        if (off) begin
            waiting <= 1'b0;
        end else if (waiting) begin
            if (node_ready) waiting <= 1'b0;
        end else if (write) begin
            if (addr == 3'd0) tx_id <= wdata;
            if (addr == 3'd1) tx_data[31:0]  <= wdata;
            if (addr == 3'd2) tx_data[63:32] <= wdata;
            if (addr == 3'd3) begin
                tx_dlc  <= wdata[3:0];
                waiting <= 1'b1;
            end
        end

    // ---- receiving ----------------------------------------------------------
    // The node holds a received frame until the next start bit, which is at least two bits away. The four
    // words are copied in the four clocks after rx_valid.
    reg [31:0]        frames [0:(4 << FIFO_BITS)-1];
    reg [31:0]        frame_word, copy_word;
    reg [FIFO_BITS:0] head, tail;               // one bit more than the address: full is not empty
    reg [1:0]         step;
    reg               copying, lost;
    reg [2:0]         last_error;
    wire              any  = (head != tail);
    wire              full = (head == {~tail[FIFO_BITS], tail[FIFO_BITS-1:0]});

    always @*
        case (step)
            2'd0:    copy_word = {rx_ext, rx_rtr, 1'b0, rx_id};
            2'd1:    copy_word = rx_data[31:0];
            2'd2:    copy_word = rx_data[63:32];
            default: copy_word = {28'd0, rx_dlc};
        endcase

    always @(posedge clk) begin
        if (copying) frames[{head[FIFO_BITS-1:0], step}] <= copy_word;
        if (read) frame_word <= frames[{tail[FIFO_BITS-1:0], addr[1:0]}];
    end

    always @(posedge clk)
        if (off) begin
            {head, tail, step} <= 0;
            {copying, lost}    <= 2'b00;
            last_error         <= 3'd0;
        end else begin
            if (command & wdata[0] & any) tail <= tail + 1'b1;
            if (command & wdata[1]) lost <= 1'b0;
            if (command & wdata[2]) last_error <= 3'd0;
            if (rx_valid) begin                 // news wins over a clear in the same clock
                if (full) lost <= 1'b1;
                else copying <= 1'b1;
            end
            if (copying) begin
                step <= step + 2'd1;
                if (step == 2'd3) begin
                    copying <= 1'b0;
                    head    <= head + 1'b1;     // only now is the frame there
                end
            end
            if (rx_err | tx_err) last_error <= code + 3'd1;
        end

    always @(posedge clk) irq <= any & ~off;

    // ---- the answer to a read -----------------------------------------------
    reg [31:0] state_word;
    reg        from_frames;
    always @(posedge clk)
        if (read) begin
            from_frames <= ~addr[2];
            case (addr[1:0])
                2'd0:    state_word <= {25'd0, enable, bus_off, passive, lost, any, node_ready & ~waiting, ~waiting};
                2'd1:    state_word <= {enable, 5'd0, sjw, 4'd0, tseg2, 3'd0, tseg1, brp};
                2'd2:    state_word <= {5'd0, last_error, rec, 7'd0, tec};
                default: state_word <= 32'd0;
            endcase
        end
    assign rdata = from_frames ? frame_word : state_word;
endmodule
`default_nettype wire
