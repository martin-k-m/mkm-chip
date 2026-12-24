// can_tx: sends one classic CAN 2.0 frame, standard or extended, data or remote.
//
// `state` names the field of the NEXT bit. At each bit_start that bit goes on the line.
// The start bit is different: it goes on the line in the clock in which a request is taken.
// Start of frame up to the last CRC bit is stuffed: after five equal bits the opposite
// bit is sent, and it counts as the first bit of the next run. If the last CRC bit
// ends a run of five, one stuff bit still follows, before the CRC delimiter.
//
// Request: hold tx_valid until tx_ready is high. tx_ready is high for one clock per bit
// while the bus is idle, and not if another node just pulled the bus low. So until its own
// start bit the node stays a normal receiver, and a waiting request does not disturb that.
// Another start bit from the last 2 clocks is still in the input flip-flops and cannot be
// seen. Then both nodes send, which needs arbitration.
// tx_done is high for one clock after the last end-of-frame bit. tx_acked is then valid
// and tells whether another node pulled the ACK slot low.
// A length code of 9 to 15 is sent as it is, with 8 data bytes, as CAN 2.0 allows.
//
// Not here yet (milestone 2): comparing the bus with what was sent, so no arbitration,
// no bit errors and no automatic retry.
module can_tx (
    input  wire        clk,
    input  wire        rst,
    input  wire        bit_start,
    input  wire        sample,
    input  wire        bit_val,
    input  wire        bus_idle,
    input  wire        tx_valid,
    output wire        tx_ready,
    input  wire [28:0] tx_id,       // standard frame: bits 10 to 0
    input  wire        tx_ext,
    input  wire        tx_rtr,
    input  wire [3:0]  tx_dlc,
    input  wire [63:0] tx_data,     // byte 0 (sent first) in bits 7 to 0
    output reg         tx_done,
    output reg         tx_acked,
    output wire        busy,
    output reg         line         // 0 dominant, 1 recessive
);
    localparam [3:0] S_IDLE = 4'd0, S_HEADER = 4'd1, S_DATA = 4'd2, S_CRC = 4'd3,
                     S_CRC_DELIM = 4'd4, S_ACK = 4'd5, S_ACK_DELIM = 4'd6, S_EOF = 4'd7,
                     S_END = 4'd8;

    reg [3:0]  state;
    reg [5:0]  count;       // bits left in this field, minus 1
    reg [37:0] header;      // id up to the length code, first bit on top
    reg [63:0] shift;       // data, first bit on top
    reg        has_data;
    reg [2:0]  last_byte;   // number of data bytes, minus 1
    reg        last;        // last stuffed-area bit on the line
    reg [2:0]  run;         // how many equal bits in a row

    wire [14:0] crc;
    wire accept     = tx_valid & tx_ready;
    wire stuffed    = (state == S_HEADER) | (state == S_DATA) | (state == S_CRC);
    wire send_stuff = (run == 3'd5) & (stuffed | (state == S_CRC_DELIM));
    wire raw        = (state == S_HEADER) ? header[37] :
                      (state == S_DATA)   ? shift[63]  :
                      (state == S_CRC)    ? crc[14]    : 1'b1;

    assign busy     = (state != S_IDLE);
    assign tx_ready = ~busy & bus_idle & bit_start & bit_val;

    can_crc15 u_crc (.clk(clk), .clear(accept), .en(bit_start & stuffed & ~send_stuff),
                     .din(raw), .crc(crc));

    always @(posedge clk) begin
        tx_done <= 1'b0;
        if (rst) begin
            state     <= S_IDLE;
            count     <= 6'd0;
            header    <= 38'd0;
            shift     <= 64'd0;
            has_data  <= 1'b0;
            last_byte <= 3'd0;
            last      <= 1'b1;
            run       <= 3'd0;
            tx_acked  <= 1'b0;
            line      <= 1'b1;
        end else if (accept) begin
            // The start bit. A 0 leaves the cleared CRC register at 0.
            line      <= 1'b0;
            last      <= 1'b0;
            run       <= 3'd1;
            // standard: id, RTR, IDE, r0, length code
            // extended: id (11), SRR, IDE, id (18), RTR, r1, r0, length code
            header    <= tx_ext ? {tx_id[28:18], 1'b1, 1'b1, tx_id[17:0], tx_rtr, 1'b0, 1'b0, tx_dlc}
                                : {tx_id[10:0], tx_rtr, 1'b0, 1'b0, tx_dlc, 20'd0};
            count     <= tx_ext ? 6'd37 : 6'd17;
            shift     <= {tx_data[7:0],   tx_data[15:8],  tx_data[23:16], tx_data[31:24],
                          tx_data[39:32], tx_data[47:40], tx_data[55:48], tx_data[63:56]};
            has_data  <= ~tx_rtr & (tx_dlc != 4'd0);
            last_byte <= tx_dlc[3] ? 3'd7 : tx_dlc[2:0] - 3'd1;
            tx_acked  <= 1'b0;
            state     <= S_HEADER;
        end else if (bit_start & send_stuff) begin
            line <= ~last;
            last <= ~last;
            run  <= 3'd1;
        end else if (bit_start & busy) begin
            line  <= raw;
            count <= count - 6'd1;
            if (stuffed) begin
                last <= raw;
                run  <= (raw == last) ? run + 3'd1 : 3'd1;
            end
            case (state)
                S_HEADER: begin
                    header <= {header[36:0], 1'b0};
                    if (count == 6'd0) begin
                        state <= has_data ? S_DATA : S_CRC;
                        count <= has_data ? {last_byte, 3'd7} : 6'd14;
                    end
                end
                S_DATA: begin
                    shift <= {shift[62:0], 1'b0};
                    if (count == 6'd0) begin
                        state <= S_CRC;
                        count <= 6'd14;
                    end
                end
                S_CRC:       if (count == 6'd0) state <= S_CRC_DELIM;
                S_CRC_DELIM: state <= S_ACK;
                S_ACK:       state <= S_ACK_DELIM;   // we send recessive, a receiver pulls it low
                S_ACK_DELIM: begin
                    state <= S_EOF;
                    count <= 6'd6;
                end
                S_EOF:       if (count == 6'd0) state <= S_END;
                default: begin                       // S_END: the last bit is over
                    state   <= S_IDLE;
                    tx_done <= 1'b1;
                end
            endcase
        end else if (sample & (state == S_ACK_DELIM)) begin
            tx_acked <= ~bit_val;                    // the ACK slot is on the line now
        end
    end
endmodule
