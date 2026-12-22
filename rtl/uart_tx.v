// uart_tx: 8N1 serial transmitter.
//
// One start bit (low), eight data bits least significant first, one stop bit (high).
// A bit lasts CLKS_PER_BIT clock cycles. The line idles high.
//
// Handshake: put the byte on `data` and raise `valid`. The byte is taken on the
// clock edge where `valid` and `ready` are both 1. `ready` is high only when the
// transmitter is idle, so a byte offered while it is busy is NOT taken: hold
// `valid` until `ready` is high. `ready` rises again at the end of the stop bit,
// so frames sent back to back are at most one clock cycle apart.
module uart_tx #(
    parameter integer CLKS_PER_BIT = 16
) (
    input  wire       clk,
    input  wire       rst,   // synchronous, active high
    input  wire [7:0] data,
    input  wire       valid,
    output wire       ready,
    output reg        tx
);
    localparam integer CW = (CLKS_PER_BIT > 2) ? $clog2(CLKS_PER_BIT) : 1;   // width of the bit counter
    localparam [1:0] S_IDLE = 2'd0, S_START = 2'd1, S_DATA = 2'd2, S_STOP = 2'd3;

    reg [1:0]  state;
    reg [CW-1:0] count; // clock cycles spent in the current bit
    reg [2:0]  bit_idx;
    reg [7:0]  shift;

    assign ready = (state == S_IDLE);

    always @(posedge clk) begin
        if (rst) begin
            state   <= S_IDLE;
            count   <= {CW{1'b0}};
            bit_idx <= 3'd0;
            shift   <= 8'd0;
            tx      <= 1'b1;
        end else begin
            case (state)
                S_IDLE: begin
                    tx <= 1'b1;
                    if (valid) begin
                        shift   <= data;
                        count   <= {CW{1'b0}};
                        tx      <= 1'b0;      // start bit begins now
                        state   <= S_START;
                    end
                end
                S_START: begin
                    if (count == CLKS_PER_BIT - 1) begin
                        count   <= {CW{1'b0}};
                        bit_idx <= 3'd0;
                        tx      <= shift[0];
                        state   <= S_DATA;
                    end else begin
                        count <= count + {{(CW-1){1'b0}},1'b1};
                    end
                end
                S_DATA: begin
                    if (count == CLKS_PER_BIT - 1) begin
                        count <= {CW{1'b0}};
                        if (bit_idx == 3'd7) begin
                            tx    <= 1'b1;    // stop bit
                            state <= S_STOP;
                        end else begin
                            bit_idx <= bit_idx + 3'd1;
                            tx      <= shift[bit_idx + 3'd1];
                        end
                    end else begin
                        count <= count + {{(CW-1){1'b0}},1'b1};
                    end
                end
                S_STOP: begin
                    if (count == CLKS_PER_BIT - 1) begin
                        count <= {CW{1'b0}};
                        state <= S_IDLE;
                    end else begin
                        count <= count + {{(CW-1){1'b0}},1'b1};
                    end
                end
                default: state <= S_IDLE;
            endcase
        end
    end
endmodule
