// Formal properties of rtl/can_bsp.v. tools/formal.py puts this text inside a scratch copy of the module, just
// before `endmodule`. The bus, the request, the serializer, `passive` and `bus_off` are free in every clock, so this holds
// for any other node and any wire. Assumed: samples and bit starts take turns, as can_btl makes them, the
// test mode is off, and `bus_off` changes only right after a sample and lasts for 2 bits or more. (can_fce is
// proven to hold it for 128 times 11 bits.)

    reg init = 1'b1;
    always @(posedge clk) init <= 1'b0;
    always @* if (init) assume (rst);
    always @* if (!init) assume (!rst);
    always @* assume (!quiet);

    reg g_read = 1'b1;                       // the current bit was read, so a bit start comes next
    always @(posedge clk) g_read <= rst ? 1'b1 : sample ? 1'b1 : bit_start ? 1'b0 : g_read;
    always @* assume (!(sample && bit_start) && !(sample && g_read) && !(bit_start && !g_read));

    reg       g_off = 1'b0, g_sampled = 1'b0;    // one clock ago
    reg [1:0] g_off_bits = 2'd0;             // samples since bus_off went high, stops at 2
    always @(posedge clk) begin
        g_off      <= bus_off & ~rst;
        g_sampled  <= sample & ~rst;
        g_off_bits <= (rst | ~bus_off) ? 2'd0 : (sample & (g_off_bits != 2'd2)) ? g_off_bits + 2'd1 : g_off_bits;
    end
    always @* if (init) assume (!bus_off);
    always @* if (!init) assume (bus_off == g_off || (g_sampled && (bus_off || g_off_bits == 2'd2)));

    reg       g_silent = 1'b0;               // this bit must be recessive
    reg       g_flag = 1'b0;                 // this bit belongs to an active flag, so it must be dominant
    reg [2:0] g_passive_left = 3'd0;         // bits of an error-passive answer that are still to come
    reg [2:0] g_active_left = 3'd0;          // bits of an active flag that are still to come
    reg       g_after = 1'b0;                // the next bit is the first one after an active flag
    always @(posedge clk) begin
        if (rst | bus_off) begin
            g_passive_left <= 3'd0;
            g_active_left  <= 3'd0;
            g_after        <= 1'b0;
            if (rst | bit_start) begin
                g_silent <= 1'b1;
                g_flag   <= 1'b0;
            end
        end else if (sample & (wrong | overload)) begin
            g_passive_left <= (wrong & passive) ? 3'd6 : 3'd0;
            g_active_left  <= (wrong & passive) ? 3'd0 : 3'd6;
            g_after        <= 1'b0;
        end else if (bit_start) begin
            g_silent <= (g_passive_left != 3'd0) | g_after;
            g_flag   <= (g_active_left != 3'd0);
            g_after  <= (g_active_left == 3'd1);
            if (g_passive_left != 3'd0) g_passive_left <= g_passive_left - 3'd1;
            if (g_active_left != 3'd0)  g_active_left  <= g_active_left - 3'd1;
        end
    end

    always @(posedge clk) if (!init) begin
        silent_when_off_or_passive: assert (!g_silent || tx);
        an_active_flag_is_dominant: assert (!g_flag || !tx);
    end

`ifdef HELPERS
    // Facts that make the induction step close: the machine's own counters and the monitor agree.
    always @(posedge clk) if (!init && state != S_OFF) begin
        assert (g_active_left == 3'd0 || g_passive_left == 3'd0);
        assert (!(state == S_FLAG) || g_active_left == (g_read ? count + 6'd1 : count));
        assert (!(state == S_FLAG) || count <= 6'd5);
        assert (g_active_left == 3'd0 || state == S_FLAG);
        assert (!g_after || g_read == 1'b0 || state == S_AFTER);
        assert (!g_after || g_read || (state == S_FLAG && count == 6'd0));
        assert (g_passive_left == 3'd0 || (state == S_PASSIVE_FLAG && {1'b0, run} + {1'b0, g_passive_left} <= (g_read ? 4'd6 : 4'd5)));
    end
    always @(posedge clk) if (!init) begin
        assert (g_active_left <= 3'd6 && g_passive_left <= 3'd6);
        assert ((state == S_OFF) == g_off);
        assert (state != S_OFF || (g_active_left == 3'd0 && g_passive_left == 3'd0 && !g_after) );
    end
`endif
