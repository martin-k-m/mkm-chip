// uart_rx: 8N1 serial receiver.
//
// The input goes through two flip-flops first (it is asynchronous to the clock).
// A falling edge starts a frame. The receiver waits half a bit and looks again:
// if the line is no longer low it was a glitch and the frame is dropped (no byte,
// no error). Otherwise it samples every CLKS_PER_BIT cycles, in the middle of each
// bit: eight data bits, least significant first, then the stop bit.
//   stop bit high -> `valid` is high for one clock and `data` holds the byte
//   stop bit low  -> `frame_err` is high for one clock and no byte is delivered. The
//                    line must then go high before a new frame can start. Otherwise
//                    the rest of the low level would look like a start bit.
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

    reg        sync0, sync1;
    reg [1:0]  state;
    reg [CW-1:0] count;
    reg [2:0]  bit_idx;
    reg [7:0]  shift;
    reg        wait_high;          // after a low stop bit: no start before the line is high

    always @(posedge clk) begin
        if (rst) begin
            sync0     <= 1'b1;
            sync1     <= 1'b1;
            state     <= S_IDLE;
            count     <= {CW{1'b0}};
            bit_idx   <= 3'd0;
            shift     <= 8'd0;
            wait_high <= 1'b0;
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
                    if (sync1) wait_high <= 1'b0;
                    else if (!wait_high) begin
                        count <= {CW{1'b0}};
                        state <= S_START;
                    end
                end
                S_START: begin
                    if (count == HALF_WAIT - 1) begin
                        if (!sync1) begin
                            count   <= {CW{1'b0}};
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
                            wait_high <= 1'b1;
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
