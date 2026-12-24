// can_btl: bit timing logic. Where does each bit start, and when do we look at it?
//
// A bit is made of time quanta. One quantum is BRP clocks:
//
//   | Sync_Seg |  Prop_Seg + Phase_Seg1  |  Phase_Seg2  |
//   |    1     |          TSEG1          |    TSEG2     |  quanta
//                                        ^ the bus is read here (sample)
//
// Prop_Seg pays for the way to the farthest node and back. In arbitration and in the ACK slot
// another node answers inside the bit, and the answer must be here before the sample.
// The two phase segments leave room to move the sample point.
//
// `q` counts the quanta of the bit. A CAN frame carries no clock, so q is corrected at
// edges from recessive to dominant, where a sender started a bit:
//   hard sync   between frames: the edge is a start of frame, so this is quantum 0
//   resync      inside a frame, by at most SJW quanta:
//                 edge before the sample: it is late, so Phase_Seg1 gets longer (q steps back)
//                 edge after the sample: it is early, so Phase_Seg2 gets shorter (q steps on)
// Two rules keep noise out: an edge counts only if the last sample was recessive, and there is
// only one sync between two samples.
//
// The cfg_* inputs hold the value minus 1, like the registers of most CAN controllers.
// `bit_start` and `sample` are high for one clock per bit. The two flip-flops on rx delay every
// edge and every sample by the same 2 clocks. Seen from outside they are part of the delay that
// Prop_Seg has to cover. SJW must not be larger than TSEG2 or Phase_Seg1.
module can_btl (
    input  wire       clk,
    input  wire       rst,
    input  wire [7:0] cfg_brp,
    input  wire [4:0] cfg_tseg1,
    input  wire [3:0] cfg_tseg2,
    input  wire [1:0] cfg_sjw,
    input  wire       rx,          // the bus, asynchronous: 0 dominant, 1 recessive
    input  wire       sync_en,     // low while this node drives the bus itself
    input  wire       hard_en,     // high when a dominant bit would be a start of frame
    output wire       bit_start,
    output wire       sample,
    output wire       bit_val      // the bus, valid with `sample`
);
    reg       sync0, sync1;
    reg [7:0] prescaler;
    reg       last_sample;         // what the bus was at the last sample
    reg       synced;              // there was a sync since the last sample
    reg [5:0] q;
    reg [5:0] cur;                 // q after the correction

    wire       tick  = (prescaler == 8'd0);
    wire [5:0] sp    = {1'b0, cfg_tseg1} + 6'd2;             // the first quantum after the sample
    wire [5:0] last  = sp + {2'b00, cfg_tseg2};              // the last quantum of the bit
    wire [5:0] jump  = {4'b0000, cfg_sjw} + 6'd1;
    wire       sync  = tick & ~sync1 & last_sample & ~synced & sync_en;
    wire       hard  = sync & hard_en;
    wire       late  = sync & ~hard_en & (q <= sp);
    wire       early = sync & ~hard_en & (q > sp);
    wire       wrap  = early & (q + jump > last);            // close enough: the next bit starts now

    always @* begin
        if (hard | wrap)
            cur = 6'd0;
        else if (late)
            cur = (q > jump) ? q - jump : 6'd0;
        else if (early)
            cur = q + jump;
        else
            cur = q;
    end

    assign bit_start = tick & ((q == 6'd0) | wrap);
    assign sample    = tick & (cur == sp);
    assign bit_val   = sync1;

    always @(posedge clk) begin
        if (rst) begin
            sync0       <= 1'b1;
            sync1       <= 1'b1;
            prescaler   <= 8'd0;
            last_sample <= 1'b1;
            synced      <= 1'b0;
            q           <= 6'd0;
        end else begin
            sync0     <= rx;
            sync1     <= sync0;
            prescaler <= tick ? cfg_brp : prescaler - 8'd1;
            if (tick)
                q <= (cur == last) ? 6'd0 : cur + 6'd1;
            if (sample) begin
                last_sample <= sync1;
                synced      <= 1'b0;
            end else if (sync) begin
                synced      <= 1'b1;
            end
        end
    end
endmodule
