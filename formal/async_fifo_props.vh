// Formal properties of rtl/async_fifo.v. tools/fifo_formal.py puts this text inside a
// scratch copy of the module, just before `endmodule`, so it can see every signal. The
// design file itself has no formal code in it.
//
// How to read it: `assume` limits what the solver may do with the inputs. `assert` must
// hold in every case that is left. `cover` asks the solver for one example.
//
// Time is a row of steps. In each step the solver may move wclk, rclk, both or neither,
// so every order of edges and every ratio of the two clocks is included.

    localparam [AW+1:0] DEPTH = 1 << AW;

    // ---- 1. The wires between the clocks -----------------------------------
    // After a pointer changes, each bit of the crossing bus arrives at its own time. In
    // every step the solver picks which bits are still late. Late bits keep the value
    // they had. All bits must have arrived before the clock that sends them ticks again
    // (on a chip that needs a timing constraint). IDEAL_WIRES: no bit is ever late.
    // The stored words themselves have no wire delay in this model.
    // fifo_formal.py connects wgray_cross and rgray_cross to these two wires.
    (* gclk *)   reg gclk;                          // the step itself
    (* anyseq *) reg [AW:0] w_late, r_late;         // a free choice in every step
    reg [AW:0] w_before, r_before;                  // what the wires showed one step ago
    always @(posedge gclk) begin
        w_before <= wgray_wire;
        r_before <= rgray_wire;
    end
`ifdef IDEAL_WIRES
    assign wgray_wire = wgray;
    assign rgray_wire = rgray;
`else
    assign wgray_wire = (w_late & w_before) | (~w_late & wgray);
    assign rgray_wire = (r_late & r_before) | (~r_late & rgray);
`endif
    wire w_arrived = (wgray_wire == wgray), r_arrived = (rgray_wire == rgray);
    always @(posedge wclk) assume (w_arrived);
    always @(posedge rclk) assume (r_arrived);

    // ---- 2. Reset ------------------------------------------------------------
    // Both resets are held together for two edges of each clock. Then each one is
    // released at any time, and never used again.
    reg [1:0] w_edges = 0, r_edges = 0;
    reg       w_run = 0, r_run = 0;
    always @(posedge wclk) begin
        if (w_edges != 2) w_edges <= w_edges + 1;
        if (!wrst) w_run <= 1;
    end
    always @(posedge rclk) begin
        if (r_edges != 2) r_edges <= r_edges + 1;
        if (!rrst) r_run <= 1;
    end
    wire ready = (w_edges == 2) && (r_edges == 2);
    always @* begin
        if (!ready) assume (wrst && rrst);
        if (w_run)  assume (!wrst);
        if (r_run)  assume (!rrst);
    end

    // ---- 3. The reference: count the words, and follow one of them -------------
    // Word number n in must be word number n out, with the same value. The solver picks
    // which word to follow, so what holds for it holds for every word.
    // These two use the ports only. With the design's own do_write and do_read, a bug in
    // those signals would change the reference in the same way and stay hidden.
    wire write_ok = winc && !wfull  && !wrst;       // a word is accepted on this wclk edge
    wire read_ok  = rinc && !rempty && !rrst;       // a word is removed on this rclk edge

    reg  [AW+1:0] words_in = 0, words_out = 0;
    wire [AW+1:0] stored = words_in - words_out;

    (* anyseq *) reg  pick;                         // a free choice in every step
    reg               followed = 0, came_out = 0;
    reg  [AW+1:0]     its_number;
    reg  [WIDTH-1:0]  its_value;
    wire              its_turn = followed && !came_out && (words_out == its_number);

    always @(posedge wclk) if (write_ok) begin
        words_in <= words_in + 1;
        if (pick && !followed) begin
            followed   <= 1;
            its_number <= words_in;
            its_value  <= wdata;
        end
    end
    always @(posedge rclk) if (read_ok) begin
        words_out <= words_out + 1;
        if (its_turn) came_out <= 1;
    end

    // ---- 4. The properties -----------------------------------------------------
    always @(posedge wclk)
        if (write_ok) no_write_when_full:  assert (stored < DEPTH);
    always @(posedge rclk) begin
        if (read_ok)  no_read_when_empty:  assert (stored > 0);
        if (read_ok && its_turn) order_and_value: assert (rdata == its_value);
    end
    always @(posedge gclk)
        if (ready)    count_in_range:      assert (stored <= DEPTH);

    // The flags may be late, but not stuck. Once the other side's pointer has arrived and
    // stays, a wrong "empty" or "full" must be gone after three edges.
    reg [2:0] empty_wait = 0, full_wait = 0;        // edges in a row with a wrong flag
    always @(posedge rclk)
        empty_wait <= (!rrst && rempty && w_arrived && stored != 0)   ? empty_wait + 1 : 0;
    always @(posedge wclk)
        full_wait  <= (!wrst && wfull  && r_arrived && stored < DEPTH) ? full_wait + 1 : 0;
    always @(posedge gclk) begin
        empty_not_stuck: assert (empty_wait <= 3);
        full_not_stuck:  assert (full_wait  <= 3);
    end

`ifndef NO_GRAY_CHECK
    reg [AW:0] wgray_old, rgray_old;                // the pointers one step ago
    always @(posedge gclk) begin
        wgray_old <= wgray;
        rgray_old <= rgray;
    end
    // x & (x - 1) is 0 when x has at most one bit set
    wire [AW:0] w_flip = wgray ^ wgray_old, r_flip = rgray ^ rgray_old;
    always @(posedge gclk) if (ready) begin
        write_pointer_one_bit: assert ((w_flip & (w_flip - 1'b1)) == 0);
        read_pointer_one_bit:  assert ((r_flip & (r_flip - 1'b1)) == 0);
    end
`endif

    // ---- 5. Covers: the interesting cases do happen ------------------------------
    reg was_full = 0;
    always @(posedge gclk) if (ready && wfull && stored == DEPTH) was_full <= 1;
    always @(posedge gclk) if (ready) begin
        full_reached:         cover (wfull && stored == DEPTH);
        empty_after_full:     cover (was_full && rempty && stored == 0);
        both_pointers_wrap:   cover (words_out == 2 * DEPTH && rempty && stored == 0);
        followed_word_out:    cover (came_out);
        a_bit_arrives_late:   cover (!w_arrived && !r_arrived);
    end
    // the reader empties a full FIFO between two write clock edges. No testbench does this
    always @(posedge wclk) if (ready && !wrst)
        read_jumps_by_depth:  cover (rgray_wire == (rgray_s1 ^ {2'b11, {(AW-1){1'b0}}}));

    // ---- 6. Helper facts, only for the induction proof -----------------------------
    // Induction starts from any state, also ones the FIFO can never be in. These facts
    // rule those out. They are asserted, not assumed, so they are checked as well.
`ifdef HELPERS
    function [AW:0] to_bin(input [AW:0] g);
        integer i;
        begin
            to_bin[AW] = g[AW];
            for (i = AW - 1; i >= 0; i = i - 1) to_bin[i] = to_bin[i+1] ^ g[i];
        end
    endfunction

    // Every pointer copy, as a distance from the oldest one (rgray_s2). In a correct
    // FIFO they are always in this order, and all inside one DEPTH.
    wire [AW:0] oldest = to_bin(rgray_s2);
    wire [AW:0] d_r1   = to_bin(rgray_s1)  - oldest;
    wire [AW:0] d_rb   = to_bin(r_before)  - oldest;
    wire [AW:0] d_r    = rbin              - oldest;
    wire [AW:0] d_w2   = to_bin(wgray_s2)  - oldest;
    wire [AW:0] d_w1   = to_bin(wgray_s1)  - oldest;
    wire [AW:0] d_wb   = to_bin(w_before)  - oldest;
    wire [AW:0] d_w    = wbin              - oldest;
    wire [AW+1:0] its_place = its_number - words_out;   // words in front of the followed one

    always @(posedge gclk) begin
        h_edges: assert (w_edges <= 2 && r_edges <= 2);
        // a side that has not started yet still has its reset values
        if (w_edges != 0 && !w_run)
            h_w_reset: assert ({wbin, wgray, rgray_s1, rgray_s2, wfull} == 0);
        if (r_edges != 0 && !r_run)
            h_r_reset: assert ({rbin, rgray, wgray_s1, wgray_s2} == 0 && rempty);
        if (w_edges == 2 && !w_run) h_w_wire: assert (w_before == 0);
        if (r_edges == 2 && !r_run) h_r_wire: assert (r_before == 0);
        if (!w_run) h_w_idle: assert (words_in  == 0 && !followed && full_wait  == 0);
        if (!r_run) h_r_idle: assert (words_out == 0 && !came_out && empty_wait == 0);
        if (w_run || r_run) h_run: assert (ready);
        if (ready) begin
            h_gray:   assert (wgray == (wbin ^ (wbin >> 1)) && rgray == (rbin ^ (rbin >> 1)));
            h_order:  assert (d_r1 <= d_rb && d_rb <= d_r && d_r <= d_w2 && d_w2 <= d_w1
                              && d_w1 <= d_wb && d_wb <= d_w && d_w <= DEPTH);
            h_step:   assert (d_w - d_wb <= 1 && d_r - d_rb <= 1);
            h_full:   assert (wfull  || d_w < DEPTH);
            h_empty:  assert (rempty || d_r < d_w2);
            // how far a pointer has got while a flag is waiting for it
            h_empty_wait: assert ((empty_wait < 1 || d_r < d_w1) && (empty_wait < 2 || d_r < d_w2)
                                  && (empty_wait < 3 || !rempty));
            h_full_wait:  assert ((full_wait < 1 || d_w - d_r1 < DEPTH) && (full_wait < 2 || d_w < DEPTH)
                                  && (full_wait < 3 || !wfull));
            h_count:  assert (words_in[AW:0] == wbin && words_out[AW:0] == rbin && stored <= DEPTH);
            h_follow: assert (followed || !came_out);
            if (followed && !came_out)
                h_word: assert (its_place < stored && mem[its_number[AW-1:0]] == its_value);
        end
    end
`endif
