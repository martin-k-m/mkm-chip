// Formal properties of rtl/can_tx.v. tools/formal.py puts this text inside a scratch copy
// of the module, just before `endmodule`. All inputs except rst are free in every clock:
// bit_start, sample, the bus and the request may do anything, in any order.
//
// The monitor below reads only `line`. It counts equal bits itself, from the start bit to
// the last bit that belongs to the stuffed region (a stuff bit after the CRC included).

    reg init = 1'b1;
    always @(posedge clk) init <= 1'b0;
    always @* if (init) assume (rst);
`ifdef FAST
    // Only to search for a planted bug: a new bit in every clock. Never used for a proof.
    always @* if (!init) assume (bit_start && !rst);
`endif

    reg       g_first = 1'b0, g_in = 1'b0;   // what `line` got at the last clock edge
    reg       g_bit = 1'b0;
    reg [3:0] g_count = 4'd1;
    wire [3:0] g_run = g_first ? 4'd1 : (line == g_bit) ? g_count + 4'd1 : 4'd1;

    // After five equal bits one more bit belongs to the region, also after the last CRC bit.
    wire [3:0] g_now = g_in ? g_run : g_count;

    always @(posedge clk) begin
        g_first <= ~rst & accept;
        g_in    <= ~rst & (accept | (bit_start & (stuffed | (state == S_CRC_DELIM & g_now == 4'd5))));
        if (g_in) begin
            g_bit   <= line;
            g_count <= g_run;
        end
    end

    wire in_region = stuffed | (state == S_CRC_DELIM);

    always @(posedge clk) if (!init) begin
        no_six_equal_bits: assert (!g_in || g_run <= 4'd5);
        recessive_when_idle: assert (busy || line);
    end

`ifdef HELPERS
    // Facts that make the induction step close: the design's own counters and the monitor agree.
    always @(posedge clk) if (!init) begin
        assert (state <= S_END);
        assert (!g_first || g_in);
        if (in_region) begin
            assert (run >= 3'd1 && run <= 3'd5);
            assert (run == g_now);
            assert (last == (g_in ? line : g_bit));
        end
    end
`endif
