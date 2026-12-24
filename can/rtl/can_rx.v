// can_rx: receives classic CAN 2.0 frames.
//
// `state` names the field of the bit that is sampled next. Stuff bits are checked and
// removed first, so the field logic never sees them.
//
// Results, each high for one clock:
//   rx_valid  a good frame. As CAN 2.0 says for receivers, at the last but one bit of
//             end of frame. The rx_* fields hold until the next start of frame.
//   rx_err    a bad frame, with rx_err_code:
//             1 stuff  six equal bits in the stuffed area
//             2 form   CRC delimiter, ACK delimiter or end of frame (bits 1 to 6) dominant
//             3 crc    reported at the ACK delimiter, where CAN places it. If the CRC
//                      delimiter is dominant, that is a form error, one bit earlier.
// After an error or an overload the receiver waits for the delimiter, 8 recessive bits in
// a row, and then for the pause of 3 bits. A dominant third pause bit is a start bit, so
// the next frame can start after 10 recessive bits. After reset it waits for 11.
//
// Like real controllers it does not check SRR, r1 and r0, and it takes a length code of
// 9 to 15 as 8 bytes (rx_dlc keeps the received code).
//
// `ack` is high during the ACK slot if the CRC was right and `listen` is low.
module can_rx (
    input  wire        clk,
    input  wire        rst,
    input  wire        bit_start,
    input  wire        sample,
    input  wire        bit_val,
    input  wire        listen,      // high: this node is the sender, so never acknowledge
    output wire        bus_idle,
    output wire        hard_en,     // idle or the last pause bit: a dominant bit starts a frame
    output reg         ack,
    output reg         rx_valid,
    output reg  [28:0] rx_id,       // standard frame: bits 10 to 0
    output reg         rx_ext,
    output reg         rx_rtr,
    output reg  [3:0]  rx_dlc,
    output reg  [63:0] rx_data,     // byte 0 (first) in bits 7 to 0, unused bytes are 0
    output reg         rx_err,
    output reg  [1:0]  rx_err_code
);
    localparam [1:0] E_STUFF = 2'd1, E_FORM = 2'd2, E_CRC = 2'd3;
    localparam [4:0] S_WAIT = 5'd0, S_IDLE = 5'd1, S_ID_A = 5'd2, S_RTR_SRR = 5'd3, S_IDE = 5'd4,
                     S_ID_B = 5'd5, S_RTR = 5'd6, S_R1 = 5'd7, S_R0 = 5'd8, S_DLC = 5'd9,
                     S_DATA = 5'd10, S_CRC = 5'd11, S_CRC_DELIM = 5'd12, S_ACK = 5'd13,
                     S_ACK_DELIM = 5'd14, S_EOF = 5'd15, S_INTER = 5'd16, S_DELIM = 5'd17;

    reg [4:0] state;
    reg [5:0] count;    // S_DATA: bits received. Other fields: bits left, minus 1
    reg       last;
    reg [2:0] run;

    wire [14:0] crc;
    wire crc_ok     = (crc == 15'd0);
    wire stuffed    = (state >= S_ID_A) & (state <= S_CRC);
    wire is_stuff   = (run == 3'd5) & (stuffed | (state == S_CRC_DELIM));
    wire field_end  = (count == 6'd0);
    wire [3:0] dlc_next  = {rx_dlc[2:0], bit_val};
    wire [2:0] last_byte = rx_dlc[3] ? 3'd7 : rx_dlc[2:0] - 3'd1;

    assign bus_idle = (state == S_IDLE);
    assign hard_en  = (state == S_IDLE) | ((state == S_INTER) & field_end);

    // The start bit is dominant and a 0 leaves a cleared CRC register at 0, so the
    // register can simply be held clear until the start bit is over.
    can_crc15 u_crc (.clk(clk), .clear(hard_en), .en(sample & stuffed & ~is_stuff),
                     .din(bit_val), .crc(crc));

    task start_of_frame;
        begin
            state   <= S_ID_A;
            count   <= 6'd10;
            last    <= 1'b0;
            run     <= 3'd1;
            rx_id   <= 29'd0;
            rx_data <= 64'd0;
        end
    endtask

    task fail(input [1:0] code);
        begin
            rx_err      <= 1'b1;
            rx_err_code <= code;
            state       <= S_DELIM;
            count       <= 6'd7;
        end
    endtask

    always @(posedge clk) begin
        rx_valid <= 1'b0;
        rx_err   <= 1'b0;
        if (rst) begin
            state       <= S_WAIT;
            count       <= 6'd10;
            last        <= 1'b1;
            run         <= 3'd0;
            ack         <= 1'b0;
            rx_id       <= 29'd0;
            rx_ext      <= 1'b0;
            rx_rtr      <= 1'b0;
            rx_dlc      <= 4'd0;
            rx_data     <= 64'd0;
            rx_err_code <= 2'd0;
        end else begin
            if (bit_start)
                ack <= (state == S_ACK) & crc_ok & ~listen;
            if (sample & is_stuff) begin
                last <= bit_val;
                run  <= 3'd1;
                if (bit_val == last)
                    fail(E_STUFF);
            end else if (sample) begin
                count <= count - 6'd1;
                if (stuffed) begin
                    last <= bit_val;
                    run  <= (bit_val == last) ? run + 3'd1 : 3'd1;
                end
                case (state)
                    S_WAIT: begin                    // after reset: 11 recessive bits in a row
                        if (!bit_val)       count <= 6'd10;
                        else if (field_end) state <= S_IDLE;
                    end
                    S_DELIM: begin                   // after an error or overload: 8 in a row
                        if (!bit_val) begin
                            count <= 6'd7;
                        end else if (field_end) begin
                            state <= S_INTER;
                            count <= 6'd2;
                        end
                    end
                    S_IDLE: if (!bit_val) start_of_frame;
                    S_ID_A: begin
                        rx_id <= {rx_id[27:0], bit_val};
                        if (field_end) state <= S_RTR_SRR;
                    end
                    S_RTR_SRR: begin                 // extended: SRR, overwritten in S_RTR
                        rx_rtr <= bit_val;
                        state  <= S_IDE;
                    end
                    S_IDE: begin
                        rx_ext <= bit_val;
                        state  <= bit_val ? S_ID_B : S_R0;
                        count  <= 6'd17;
                    end
                    S_ID_B: begin
                        rx_id <= {rx_id[27:0], bit_val};
                        if (field_end) state <= S_RTR;
                    end
                    S_RTR: begin
                        rx_rtr <= bit_val;
                        state  <= S_R1;
                    end
                    S_R1: state <= S_R0;
                    S_R0: begin
                        state <= S_DLC;
                        count <= 6'd3;
                    end
                    S_DLC: begin
                        rx_dlc <= dlc_next;
                        if (field_end) begin
                            state <= (rx_rtr | (dlc_next == 4'd0)) ? S_CRC : S_DATA;
                            count <= (rx_rtr | (dlc_next == 4'd0)) ? 6'd14 : 6'd0;
                        end
                    end
                    S_DATA: begin                    // most significant bit of each byte first
                        rx_data[{count[5:3], ~count[2:0]}] <= bit_val;
                        count <= count + 6'd1;
                        if (count == {last_byte, 3'd7}) begin
                            state <= S_CRC;
                            count <= 6'd14;
                        end
                    end
                    S_CRC: if (field_end) state <= S_CRC_DELIM;
                    S_CRC_DELIM: begin
                        if (!bit_val) fail(E_FORM);
                        else          state <= S_ACK;
                    end
                    S_ACK: state <= S_ACK_DELIM;     // either value is fine for a receiver
                    S_ACK_DELIM: begin
                        state <= S_EOF;
                        count <= 6'd6;
                        if (!crc_ok)       fail(E_CRC);
                        else if (!bit_val) fail(E_FORM);
                    end
                    S_EOF: begin
                        if (field_end) begin         // last bit: dominant is not an error here
                            state <= bit_val ? S_INTER : S_DELIM;
                            count <= bit_val ? 6'd2 : 6'd7;
                        end else if (!bit_val) begin
                            fail(E_FORM);
                        end else if (count == 6'd1) begin
                            rx_valid <= 1'b1;
                        end
                    end
                    S_INTER: begin                   // 3 bits. A dominant third bit is a start of frame
                        if (field_end) begin
                            if (bit_val) state <= S_IDLE;
                            else         start_of_frame;
                        end else if (!bit_val) begin // overload. Sending the flag: milestone 2
                            state <= S_DELIM;
                            count <= 6'd7;
                        end
                    end
                    default: state <= S_WAIT;
                endcase
            end
        end
    end
endmodule
