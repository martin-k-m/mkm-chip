// can_bsp: the bit stream processor, the one state machine that follows the frame on the bus.
//
// `state` names the field of the bit that is sampled next. Stuff bits are checked and
// removed first, so the field logic never sees them. The machine follows every frame, also one
// that this node sends. `is_tx` says that this node is the transmitter.
//
// Arbitration. At every sample the node compares the bus with the bit it sent. While the id is
// on the bus, sent recessive and read dominant means that a frame with a lower id is there too. This
// node then clears is_tx, sends nothing more and is a receiver, from this same bit on. It has
// followed the frame all the time, so it has the id and the CRC of the winner. Its own frame
// stays in the buffer and goes out when the bus is idle again. Every other difference
// is a bit error.
//
// Only this module decides what goes on the bus. All decisions are made from what was read up
// to the last sample. The next bit goes out with the next bit_start, from a register, so the
// tx pin cannot glitch. Dominant is one of:
//   a bit from the serializer, while is_tx is high
//   the start bit, if a frame waits and the bus is idle
//   the ACK bit, if this node is a receiver and the CRC was right
//   a bit of an error flag or an overload flag
//
// A frame that waits (`pending`) is sent when the bus is idle. If another node was a little faster
// and its start bit is read first, this node takes that start bit as its own and sends the
// first id bit next. The same holds for a start bit in the last pause bit. tx_done is high for one
// clock after the last end-of-frame bit.
//
// Errors. A node that finds one tells all others with an error flag: 6 dominant bits from the
// next bit on. That breaks the stuffing rule or a fixed bit, so they all find an error too and
// send a flag of their own. Then every node waits for the first recessive bit and for 7 more,
// the delimiter, and the pause of 3 bits follows. The frame of the sender is still in the buffer
// and goes out again, with a new arbitration. The code tells what was wrong:
//             0 bit    this node sent another bit than it read
//             1 stuff  six equal bits in the stuffed area
//             2 form   CRC delimiter, ACK delimiter, end of frame or error delimiter dominant
//             3 crc    reported at the ACK delimiter, where CAN places it. If the CRC
//                      delimiter is dominant, that is a form error, one bit earlier.
//             4 ack    nobody acknowledged the frame that this node sends
// rx_err is high for one clock if the node was a receiver, tx_err if it was the transmitter. A
// bit error inside the node's own flag starts a new flag.
//
// An overload flag looks the same but is no error. It answers a dominant bit in the first two pause
// bits, in the last bit of the delimiter, or, for a receiver, in the last end-of-frame bit.
//
// rx_valid is high for one clock for a good frame. As CAN 2.0 says for receivers, that is at the
// last but one bit of end of frame. The rx_* fields hold until the next start of frame. For the
// transmitter the last bit counts too. So if only that one is wrong, the frame is sent again and the
// receivers get it twice. CAN is like that.
//
// After reset the node waits for 11 recessive bits. Like real controllers it does not check SRR, r1
// and r0, and it takes a length code of 9 to 15 as 8 bytes (rx_dlc keeps the received code).
//
// `quiet` is a test mode. The node then sends no flags, does not ask for an ACK (tx_acked tells) and
// drops its frame after an error. The tests that play fixed bit strings use it.
//
// Not here yet: error counters. Every error flag is an active one.
module can_bsp (
    input  wire        clk,
    input  wire        rst,
    input  wire        quiet,
    input  wire        bit_start,
    input  wire        sample,
    input  wire        bit_val,
    input  wire        pending,     // a frame waits in the buffer
    input  wire        ser_bit,     // from the serializer: the next bit of that frame
    output wire        ser_load,
    output wire        ser_next,
    output reg         tx,          // 0 dominant, 1 recessive
    output reg         is_tx,
    output reg         tx_done,
    output reg         tx_acked,
    output reg         tx_lost,
    output reg         tx_err,
    output wire        hard_en,     // idle or the last pause bit: a dominant bit starts a frame
    output reg         rx_valid,
    output reg  [28:0] rx_id,       // standard frame: bits 10 to 0
    output reg         rx_ext,
    output reg         rx_rtr,
    output reg  [3:0]  rx_dlc,
    output reg  [63:0] rx_data,     // byte 0 (first) in bits 7 to 0, unused bytes are 0
    output reg         rx_err,
    output reg  [2:0]  rx_err_code
);
    localparam [2:0] E_BIT = 3'd0, E_STUFF = 3'd1, E_FORM = 3'd2, E_CRC = 3'd3, E_ACK = 3'd4;
    localparam [4:0] S_WAIT = 5'd0, S_IDLE = 5'd1, S_ID_A = 5'd2, S_RTR_SRR = 5'd3, S_IDE = 5'd4,
                     S_ID_B = 5'd5, S_RTR = 5'd6, S_R1 = 5'd7, S_R0 = 5'd8, S_DLC = 5'd9,
                     S_DATA = 5'd10, S_CRC = 5'd11, S_CRC_DELIM = 5'd12, S_ACK = 5'd13,
                     S_ACK_DELIM = 5'd14, S_EOF = 5'd15, S_INTER = 5'd16, S_DELIM = 5'd17,
                     S_FLAG = 5'd18, S_AFTER = 5'd19;

    reg [4:0] state;
    reg [5:0] count;    // S_DATA: bits received. Other fields: bits left, minus 1
    reg       last;
    reg [2:0] run;
    reg       finished; // the last end-of-frame bit was read, and it was good

    wire [14:0] crc;
    wire crc_ok     = (crc == 15'd0);
    wire stuffed    = (state >= S_ID_A) & (state <= S_CRC);
    wire is_stuff   = (run == 3'd5) & (stuffed | (state == S_CRC_DELIM));
    wire field_end  = (count == 6'd0);
    wire [3:0] dlc_next  = {rx_dlc[2:0], bit_val};
    wire [2:0] last_byte = rx_dlc[3] ? 3'd7 : rx_dlc[2:0] - 3'd1;

    wire in_frame   = (state >= S_ID_A) & (state <= S_EOF);
    wire own_start  = (state == S_IDLE) & ~tx;       // this node is sending a start bit
    wire send_start = (state == S_IDLE) & pending;
    wire send_ack   = (state == S_ACK) & crc_ok & ~is_tx;
    wire send_flag  = (state == S_FLAG);
    wire send_bit   = in_frame & is_tx & ~ser_bit;

    // The arbitration field: id, SRR or RTR, IDE, and RTR of an extended frame
    // A stuff bit in the place of IDE is not in it: a recessive one follows a dominant RTR of a standard frame.
    wire arbitration = (state == S_ID_A) | (state == S_RTR_SRR) | ((state == S_IDE) & ~is_stuff) |
                       (state == S_ID_B) | (state == S_RTR);
    // Sent dominant and read recessive is always an error, also for an ACK, a start bit or a flag.
    // Sent recessive and read dominant is fine in the ACK slot and lost arbitration in the
    // arbitration field, except for a stuff bit: there it is a stuff error.
    wire sent_0_read_1 = ~tx & bit_val;
    wire sent_1_read_0 = is_tx & in_frame & tx & ~bit_val;
    wire bit_error     = sent_0_read_1 | (sent_1_read_0 & ~arbitration & (state != S_ACK));
    wire start_read    = ~bit_val & hard_en;

    assign ser_load = sample & start_read & pending;
    assign ser_next = sample & is_tx;
    assign hard_en  = (state == S_IDLE) | ((state == S_INTER) & field_end);

    // What is wrong with the bit that is read now?
    reg       wrong;
    reg [2:0] code;
    reg       overload;
    always @* begin
        wrong    = 1'b0;
        code     = E_BIT;
        overload = 1'b0;
        if (bit_error) begin
            wrong = 1'b1;
        end else if (is_stuff) begin
            wrong = (bit_val == last);
            code  = E_STUFF;
        end else begin
            case (state)
                S_CRC_DELIM: begin
                    wrong = ~bit_val;
                    code  = E_FORM;
                end
                S_ACK: begin                         // for a receiver either value is fine
                    wrong = is_tx & bit_val & ~quiet;
                    code  = E_ACK;
                end
                S_ACK_DELIM: begin
                    wrong = ~crc_ok | ~bit_val;
                    code  = crc_ok ? E_FORM : E_CRC;
                end
                S_EOF, S_DELIM: begin                // the last bit is special in both
                    wrong    = ~bit_val & ~field_end & ~(quiet & (state == S_DELIM));
                    overload = ~bit_val & field_end;
                    code     = E_FORM;
                end
                S_INTER: overload = ~bit_val & ~field_end;
                default: ;
            endcase
        end
    end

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
            is_tx    <= pending;
            tx_acked <= 1'b0;
        end
    endtask

    task send_a_flag;                                // for an error or an overload
        begin
            state <= quiet ? S_DELIM : S_FLAG;
            count <= quiet ? 6'd7 : 6'd5;
        end
    endtask

    always @(posedge clk) begin
        rx_valid <= 1'b0;
        rx_err   <= 1'b0;
        tx_done  <= 1'b0;
        tx_lost  <= 1'b0;
        tx_err   <= 1'b0;
        if (rst) begin
            state       <= S_WAIT;
            count       <= 6'd10;
            last        <= 1'b1;
            run         <= 3'd0;
            tx          <= 1'b1;
            is_tx       <= 1'b0;
            tx_acked    <= 1'b0;
            finished    <= 1'b0;
            rx_id       <= 29'd0;
            rx_ext      <= 1'b0;
            rx_rtr      <= 1'b0;
            rx_dlc      <= 4'd0;
            rx_data     <= 64'd0;
            rx_err_code <= 3'd0;
        end else begin
            if (bit_start) begin
                tx       <= ~(send_bit | send_start | send_ack | send_flag);
                tx_done  <= finished;                // the last bit is over
                finished <= 1'b0;
            end
            if (sample & wrong) begin
                rx_err      <= ~(is_tx | own_start);
                tx_err      <= is_tx | own_start;
                is_tx       <= (is_tx | own_start) & ~quiet;
                rx_err_code <= code;
                send_a_flag;
            end else if (sample & overload) begin
                send_a_flag;
            end else if (sample & is_stuff) begin
                last <= bit_val;
                run  <= 3'd1;
            end else if (sample) begin
                count <= count - 6'd1;
                if (sent_1_read_0 & arbitration) begin
                    is_tx   <= 1'b0;
                    tx_lost <= 1'b1;
                end
                if (stuffed) begin
                    last <= bit_val;
                    run  <= (bit_val == last) ? run + 3'd1 : 3'd1;
                end
                case (state)
                    S_WAIT: begin                    // after reset: 11 recessive bits in a row
                        if (!bit_val)       count <= 6'd10;
                        else if (field_end) state <= S_IDLE;
                    end
                    S_FLAG: if (field_end) state <= S_AFTER;    // 6 dominant bits
                    S_AFTER: if (bit_val) begin      // others may still send their flags
                        state <= S_DELIM;
                        count <= 6'd6;
                    end
                    S_DELIM: begin                   // 8 recessive bits, with the one in S_AFTER
                        if (!bit_val) begin          // only in quiet mode: start again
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
                    S_CRC_DELIM: state <= S_ACK;
                    S_ACK: begin
                        state <= S_ACK_DELIM;
                        if (is_tx) tx_acked <= ~bit_val;
                    end
                    S_ACK_DELIM: begin
                        state <= S_EOF;
                        count <= 6'd6;
                    end
                    S_EOF: begin
                        if (field_end) begin
                            state    <= S_INTER;
                            count    <= 6'd2;
                            finished <= is_tx;
                        end else if (count == 6'd1) begin
                            rx_valid <= ~is_tx;
                        end
                    end
                    S_INTER: if (field_end) begin    // 3 bits. A dominant third bit is a start of frame
                        if (bit_val) begin
                            state <= S_IDLE;
                            is_tx <= 1'b0;
                        end else begin
                            start_of_frame;
                        end
                    end
                    default: state <= S_WAIT;
                endcase
            end
        end
    end
endmodule
