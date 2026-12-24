// uart_rx: 8N1 serial receiver.
//
// The input goes through two flip-flops first (it is asynchronous to the clock).
// A falling edge starts a frame. The receiver waits half a bit and looks again:
// if the line is no longer low it was a glitch and the frame is dropped (no byte,
// no error). Otherwise it samples every CLKS_PER_BIT cycles, in the middle of each
// bit: eight data bits, least significant first, then the stop bit.
//   stop bit high -> `valid` is high for one clock and `data` holds the byte
//   stop bit low  -> `frame_err` is high for one clock and no byte is delivered. Then:
//     - the line goes high within one bit: a new frame starts at the next falling edge
//     - it stays low for one bit: with no gap between frames that is the next start bit,
//       which has no falling edge of its own. The frame is timed from this look
//     - all data bits were 0 too: a break. Wait until the line is high
// There is no buffer: `data` is only meaningful while `valid` is high, and the
// next byte can arrive CLKS_PER_BIT * 9.5 cycles later at the earliest.
// CLKS_PER_BIT must be at least 4. The two synchronizer flip-flops delay the view
// of the line by 2 clocks, but the half-bit wait starts when that late view shows
// the start edge, so the samples still land in the middle of the bits.
module uart_rx #(
    parameter integer CLKS_PER_BIT = 16
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rx,
    output reg  [7:0] data,
    output reg        valid,
    output reg        frame_err
);
    localparam integer CW = (CLKS_PER_BIT > 2) ? $clog2(CLKS_PER_BIT) : 1;   // width of the bit counter
    localparam [1:0] S_IDLE = 2'd0, S_START = 2'd1, S_DATA = 2'd2, S_STOP = 2'd3;
    localparam integer HALF_WAIT = CLKS_PER_BIT / 2;   // clocks to wait in S_START

    // After a low stop bit there is no edge to measure from, so clock errors add up over
    // two frames. The data bits are read a little before their middle (3/8 of a bit), so
    // that a sender with 96 % of the bit time is still read right.
    localparam [CW-1:0] AFTER_LOW_STOP = CLKS_PER_BIT * 3 / 8;

    reg        sync0, sync1;
    reg [1:0]  state;
    reg [CW-1:0] count;
    reg [2:0]  bit_idx;
    reg [7:0]  shift;
    reg        low_stop;           // the last stop bit was low, and the line was not high since

    always @(posedge clk) begin
        if (rst) begin
            sync0     <= 1'b1;
            sync1     <= 1'b1;
            state     <= S_IDLE;
            count     <= {CW{1'b0}};
            bit_idx   <= 3'd0;
            shift     <= 8'd0;
            low_stop  <= 1'b0;
            data      <= 8'd0;
            valid     <= 1'b0;
            frame_err <= 1'b0;
        end else begin
            sync0     <= rx;
            sync1     <= sync0;
            valid     <= 1'b0;
            frame_err <= 1'b0;
            case (state)
                S_IDLE: begin
                    if (sync1) low_stop <= 1'b0;
                    else if (!low_stop) begin
                        count <= {CW{1'b0}};
                        state <= S_START;
                    end
                end
                S_START: begin
                    if (low_stop && sync1) begin
                        low_stop <= 1'b0;
                        state    <= S_IDLE;
                    end else if (count == (low_stop ? CLKS_PER_BIT - 1 : HALF_WAIT - 1)) begin
                        low_stop <= 1'b0;
                        if (!sync1) begin
                            count   <= low_stop ? AFTER_LOW_STOP : {CW{1'b0}};
                            bit_idx <= 3'd0;
                            state   <= S_DATA;
                        end else begin
                            state <= S_IDLE;   // glitch: not a start bit
                        end
                    end else begin
                        count <= count + {{(CW-1){1'b0}},1'b1};
                    end
                end
                S_DATA: begin
                    if (count == CLKS_PER_BIT - 1) begin
                        count         <= {CW{1'b0}};
                        shift[bit_idx] <= sync1;
                        if (bit_idx == 3'd7) begin
                            state <= S_STOP;
                        end else begin
                            bit_idx <= bit_idx + 3'd1;
                        end
                    end else begin
                        count <= count + {{(CW-1){1'b0}},1'b1};
                    end
                end
                S_STOP: begin
                    if (count == CLKS_PER_BIT - 1) begin
                        count <= {CW{1'b0}};
                        state <= S_IDLE;
                        if (sync1) begin
                            data  <= shift;
                            valid <= 1'b1;
                        end else begin
                            frame_err <= 1'b1;
                            low_stop  <= 1'b1;
                            if (shift != 8'd0) state <= S_START;
                        end
                    end else begin
                        count <= count + {{(CW-1){1'b0}},1'b1};
                    end
                end
                default: state <= S_IDLE;
            endcase
        end
    end
endmodule
