// can_bit_timing: where does each bit start, and when do we look at it?
//
// One CAN bit is CLKS_PER_BIT clocks. `phase` counts the clocks inside the bit. The
// line is read once per bit, at three quarters (SAMPLE). A CAN frame carries no clock,
// so the counter is corrected at every falling edge (recessive to dominant), because
// a falling edge is where the sender started a bit:
//   hard sync   between frames: the edge is a start of frame, so phase becomes 0
//   resync      inside a frame: phase moves towards 0 by at most SJW clocks
//                 edge before our sample point -> the sender is late, step back
//                 edge after our sample point  -> the sender is early, step forward
// Bit stuffing makes sure that a falling edge comes at least every 10 bits.
//
// `cur` is the phase of this clock after the correction. `bit_start` and `sample` are
// high for one clock per bit. The two flip-flops on rx delay every edge and every
// sample by the same 2 clocks, so they do not move the sample point inside the bit.
// CLKS_PER_BIT must be at least 12.
module can_bit_timing #(
    parameter integer CLKS_PER_BIT = 16
) (
    input  wire clk,
    input  wire rst,
    input  wire rx,          // the bus, asynchronous: 0 dominant, 1 recessive
    input  wire sync_en,     // low while this node drives the bus itself
    input  wire hard_en,     // high between frames
    output wire bit_start,
    output wire sample,
    output wire bit_val      // the bus, valid with `sample`
);
    localparam integer W      = $clog2(CLKS_PER_BIT);
    localparam [W-1:0] SAMPLE = (CLKS_PER_BIT * 3) / 4;
    localparam [W-1:0] SJW    = CLKS_PER_BIT / 8;
    localparam [W-1:0] LAST   = CLKS_PER_BIT - 1;

    reg         sync0, sync1, prev;
    reg [W-1:0] phase;
    reg [W-1:0] cur;

    wire falling = prev & ~sync1 & sync_en;
    wire hard    = falling & hard_en;
    wire late    = falling & ~hard_en & (phase <= SAMPLE);
    wire early   = falling & ~hard_en & (phase > SAMPLE);
    wire wrap    = early & (phase > LAST - SJW);   // close enough: the next bit starts now

    always @* begin
        if (hard | wrap)
            cur = {W{1'b0}};
        else if (late)
            cur = (phase > SJW) ? phase - SJW : {W{1'b0}};
        else if (early)
            cur = phase + SJW;
        else
            cur = phase;
    end

    assign bit_start = (phase == {W{1'b0}}) | wrap;
    assign sample    = (cur == SAMPLE);
    assign bit_val   = sync1;

    always @(posedge clk) begin
        if (rst) begin
            sync0 <= 1'b1;
            sync1 <= 1'b1;
            prev  <= 1'b1;
            phase <= {W{1'b0}};
        end else begin
            sync0 <= rx;
            sync1 <= sync0;
            prev  <= sync1;
            phase <= (cur == LAST) ? {W{1'b0}} : cur + 1'b1;
        end
    end
endmodule
