// Formal property of rtl/can_btl.v. tools/formal.py puts this text inside a scratch
// copy of the module, just before `endmodule`. The bus is free in every clock, so every
// kind of noise is included.
//
// Inside a frame (hard_en low) CAN 2.0 allows one synchronization per bit, by at most SJW.
// So two sample points are never closer than CLKS_PER_BIT - SJW clocks and never further
// apart than CLKS_PER_BIT + SJW, whatever the line does.

    parameter integer CLKS_PER_BIT = 16;
    localparam integer TO_SAMPLE = CLKS_PER_BIT * 3 / 4;     // the timing that the tests use
    always @* assume (cfg_brp == 8'd0 && cfg_tseg1 == TO_SAMPLE - 2 &&
                      cfg_tseg2 == CLKS_PER_BIT - TO_SAMPLE - 1 && cfg_sjw == CLKS_PER_BIT / 8 - 1);

    reg init = 1'b1;
    always @(posedge clk) init <= 1'b0;
    always @* if (init) assume (rst);
    always @* if (!init) assume (!rst);
    always @* assume (!hard_en);

    reg       g_seen = 1'b0;                 // there was a sample point before
    reg [7:0] g_since = 8'd0;                // clocks since then, stops at 255
    always @(posedge clk) begin
        if (rst) begin
            g_seen  <= 1'b0;
            g_since <= 8'd0;
        end else if (sample) begin
            g_seen  <= 1'b1;
            g_since <= 8'd1;
        end else if (g_since != 8'd255)
            g_since <= g_since + 8'd1;
    end

    always @(posedge clk) if (!init && !rst && g_seen) begin
        sample_not_early: assert (!sample || g_since >= CLKS_PER_BIT - (CLKS_PER_BIT / 8));
        sample_not_late: assert (g_since <= CLKS_PER_BIT + (CLKS_PER_BIT / 8));
    end

`ifdef HELPERS
    // Facts that make the induction step close. One clock per quantum, so the prescaler never counts.
    // `g_nominal` is what q says about the clocks since the last sample. It is exact until
    // the one sync that is allowed, and off by at most SJW after it.
    localparam integer SJW = CLKS_PER_BIT / 8;
    wire [7:0] g_nominal = (q > sp) ? q - sp : q + CLKS_PER_BIT - sp;
    always @(posedge clk) if (!init) begin
        assert (prescaler == 8'd0);
        assert (q <= last);
        if (g_seen) begin
            assert (g_since >= 8'd1);
            assert (g_nominal <= g_since + (synced ? SJW : 0));
            assert (g_since <= g_nominal + (synced ? SJW : 0));
        end
    end
`endif
