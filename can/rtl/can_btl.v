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
// only one sync between two samples. One exception for the hard sync: if the bus did not stay
// dominant for `hold` quanta, it was a spike, and the next edge may still be the start bit.
//
// A node also syncs while it sends, because in arbitration another node may take the lead. One edge
// is left out: a late one while the node sends dominant itself. That can be its own edge, which
// comes back with the delay of the bus. Following it would make every bit longer.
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
    input  wire       driving,     // this node sends a dominant bit
    input  wire       hard_en,     // high when a dominant bit would be a start of frame
    output wire       bit_start,
    output wire       sample,
    output wire       bit_val      // the bus, valid with `sample`
);
    reg       sync0, sync1;
    reg       prev;                // the bus one quantum ago
    reg [7:0] prescaler;
    reg       last_sample;         // what the bus was at the last sample
    reg       synced;              // there was a sync since the last sample
    reg [2:0] held;                // dominant quanta since a hard sync, stops at `hold`
    reg [5:0] q;
    reg [5:0] cur;                 // q after the correction

    wire       tick  = (prescaler == 8'd0);
    wire [5:0] sp    = {1'b0, cfg_tseg1} + 6'd2;             // the first quantum after the sample
    wire [5:0] last  = sp + {2'b00, cfg_tseg2};              // the last quantum of the bit
    wire [5:0] jump  = {4'b0000, cfg_sjw} + 6'd1;
    wire [2:0] hold  = (cfg_sjw == 2'd0) ? 3'd2 : jump[2:0];
    wire       edge_ = tick & prev & ~sync1 & ~(driving & (q <= sp));
    wire       may   = last_sample & ~synced;
    wire       hard  = edge_ & hard_en & (held != hold);
    wire       late  = edge_ & ~hard_en & may & (q <= sp);
    wire       early = edge_ & ~hard_en & may & (q > sp);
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
            prev        <= 1'b1;
            last_sample <= 1'b1;
            held        <= 3'd0;
            synced      <= 1'b0;
            q           <= 6'd0;
        end else begin
            sync0     <= rx;
            sync1     <= sync0;
            prescaler <= tick ? cfg_brp : prescaler - 8'd1;
            if (tick) begin
                prev   <= sync1;
                q      <= (cur >= last) ? 6'd0 : cur + 6'd1;
            end
            if (sample) begin
                last_sample <= sync1;
                synced      <= 1'b0;
                held        <= 3'd0;
            end else if (tick) begin
                if (hard | late | early)
                    synced <= 1'b1;
                if (hard)
                    held <= 3'd1;
                else if ((held != 3'd0) & (held != hold))
                    held <= sync1 ? 3'd0 : held + 3'd1;
            end
        end
    end
endmodule
