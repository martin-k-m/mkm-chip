// Formal properties of rtl/can_txser.v. tools/formal.py puts this text inside a scratch copy
// of the module, just before `endmodule`. All inputs except rst are free in every clock:
// load, next and the frame may do anything, in any order.
//
// The monitor counts equal bits itself, from the start bit (sent before `load`) to the last
// bit that belongs to the stuffed region (a stuff bit after the CRC included).

    reg init = 1'b1;
    always @(posedge clk) init <= 1'b0;
    always @* if (init) assume (rst);
`ifdef FAST
    // Only to search for a planted bug: a new bit in every clock. Never used for a proof.
    always @* if (!init) assume (next && !rst);
`endif

    reg       g_in = 1'b0;                   // the last bit was inside the region
    reg       g_bit = 1'b0;
    reg [3:0] g_count = 4'd1;

    // After five equal bits one more bit belongs to the region, also after the last CRC bit.
    wire g_region = g_in & ((field != F_END) | (g_count == 4'd5));

    always @(posedge clk) begin
        if (rst) begin
            g_in <= 1'b0;
        end else if (load) begin
            g_in    <= 1'b1;
            g_bit   <= 1'b0;
            g_count <= 4'd1;
        end else if (next) begin
            g_in <= g_region;
            if (g_region) begin
                g_bit   <= bit_out;
                g_count <= (bit_out == g_bit) ? g_count + 4'd1 : 4'd1;
            end
        end
    end

    always @(posedge clk) if (!init) begin
        no_six_equal_bits: assert (!g_in || g_count <= 4'd5);
        recessive_after_the_crc: assert (g_region || bit_out);
    end

`ifdef HELPERS
    // Facts that make the induction step close: the design's own counters and the monitor agree.
    always @(posedge clk) if (!init) begin
        if (g_in) begin
            assert (run >= 3'd1 && run <= 3'd5);
            assert (run == g_count);
            assert (last == g_bit);
        end else begin
            assert (field == F_END);
            assert (run != 3'd5);
        end
    end
`endif
