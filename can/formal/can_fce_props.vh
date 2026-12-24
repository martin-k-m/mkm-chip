// Formal properties of rtl/can_fce.v. tools/formal.py puts this text inside a scratch copy of the
// module, just before `endmodule`. Every input is free. The one assumption is what the header of
// the module asks for: at most one event at a time.

    reg init = 1'b1;
    always @(posedge clk) init <= 1'b0;
    always @* if (init) assume (rst);
    wire [2:0] g_events = err + dom_passive + dom_first + dom_eight + ok;
    always @* assume (g_events <= 3'd1);

    // one clock ago
    reg       g_rst, g_tx, g_event, g_ok, g_off, g_err, g_flag, g_free;
    reg [8:0] g_tec;
    reg [7:0] g_rec;
    always @(posedge clk) begin
        g_rst     <= rst;
        g_tx      <= is_tx;
        g_event   <= err | dom_passive | dom_first | dom_eight;
        g_ok      <= ok;
        g_off     <= tec >= 9'd256;
        g_err     <= err;
        g_flag    <= in_flag;
        g_free    <= (no_ack & ((tec >= 9'd128) | (rec >= 8'd128))) | arb_stuff;
        g_tec     <= tec;
        g_rec     <= rec;
    end

    // rule 12, counted again: how often were there 11 recessive bits in a row?
    reg       g_wish = 1'b0;                 // recover was high, in any clock of this bus-off
    reg       g_asked = 1'b0;                // the same, seen at a sample
    reg [3:0] g_run = 4'd0;
    reg [8:0] g_groups = 9'd0;
    always @(posedge clk) begin
        if (rst | (tec < 9'd256)) begin
            g_wish <= 1'b0; g_asked <= 1'b0; g_run <= 4'd0; g_groups <= 9'd0;
        end else begin
            g_wish <= g_wish | recover;
            if (sample) g_asked <= g_asked | g_wish | recover;
            if (sample & g_asked) begin
                g_run    <= (bit_val & (g_run != 4'd10)) ? g_run + 4'd1 : 4'd0;
                g_groups <= g_groups + (bit_val & (g_run == 4'd10));
            end
        end
    end

    // a node that sees nothing wrong but missing ACKs, on a bus without other dominant bits
    reg g_lone = 1'b1;
    always @(posedge clk) if (rst) g_lone <= 1'b1;
                          else if (((err & ~(is_tx & no_ack)) | dom_passive | dom_first | dom_eight)) g_lone <= 1'b0;

    always @(posedge clk) if (!init) begin
        counters_in_range: assert (tec <= 9'd263 && rec <= 8'd135);
        passive_is_128: assert (passive == ((tec >= 9'd128) | (rec >= 8'd128)));
        bus_off_is_256: assert (bus_off == (tec >= 9'd256));
        lone_node_never_off: assert (!g_lone || tec <= 9'd135);
        if (!g_rst) begin
            tec_up_by_8: assert (tec <= g_tec || (tec == g_tec + 9'd8 && g_event && g_tx && !g_off));
            tec_down_by_1: assert (tec >= g_tec || g_off || (tec == g_tec - 9'd1 && g_ok && g_tx));
            error_counts_for_a_sender: assert (!(g_err && g_tx && !g_off && !g_free) || tec == g_tec + 9'd8);
            rec_up: assert (rec <= g_rec || (g_event && !g_tx && !g_off &&
                            (rec == g_rec + 8'd8 || (rec == g_rec + 8'd1 && g_err && !g_flag))));
            rec_down: assert (rec >= g_rec || g_off || (g_ok && !g_tx && (rec == g_rec - 8'd1 || (g_rec >= 8'd128 && rec == 8'd127))));
            off_stays: assert (!g_off || tec == g_tec || (tec == 9'd0 && rec == 8'd0));
            back_after_128_groups: assert (!(g_off && tec < 9'd256) || g_groups == 9'd128);
        end
    end

`ifdef HELPERS
    // Facts that make the induction step close: the block's own group counter and the monitor agree.
    always @(posedge clk) if (!init) begin
        if (tec >= 9'd256) begin
            assert (g_wish == asked);
            assert (g_asked == recovering);
            assert (recovering || (g_run == 4'd0 && g_groups == 9'd0));
            assert (!recovering || (g_run == run && g_groups == {2'b00, groups}));
        end else
            assert (!recovering && !asked);
        assert (run <= 4'd10);
    end
`endif
