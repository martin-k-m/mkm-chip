// Counts which cases a testbench of the FIFO really reaches. It only looks, it checks
// nothing. tools/fifo_coverage.py compiles it next to a testbench as a second top module.
//   `FIFO  path of the async_fifo instance      `AW  its address width
//   `TX    path of the uart_tx instance (only for the testbenches of uart_tx_fifo)
//   `TOP   path of the uart_tx_fifo instance (the same)
// Every line that is printed at the end is "cov <name> <times seen>".
`timescale 1ns/1ps
module fifo_cover;
    localparam integer AW = `AW, DEPTH = 1 << AW;

    wire          wclk = `FIFO.wclk, wrst = `FIFO.wrst, winc = `FIFO.winc, wfull  = `FIFO.wfull;
    wire          rclk = `FIFO.rclk, rrst = `FIFO.rrst, rinc = `FIFO.rinc, rempty = `FIFO.rempty;
    wire [AW:0]   wbin = `FIFO.wbin, rbin = `FIFO.rbin;
    wire [AW:0]   words = wbin - rbin;            // words inside at this moment

    function [AW:0] to_bin(input [AW:0] g);
        integer k;
        begin
            to_bin[AW] = g[AW];
            for (k = AW - 1; k >= 0; k = k - 1) to_bin[k] = to_bin[k+1] ^ g[k];
        end
    endfunction

    integer i;
    integer write_at [0:2*DEPTH], read_at [0:2*DEPTH];       // by words inside
    integer wptr [0:2*DEPTH], rptr [0:2*DEPTH];              // by pointer value
    integer wstep [0:2*DEPTH], rstep [0:2*DEPTH];            // steps of the pointer that is seen
    integer refused_full = 0, refused_room = 0, refused_empty = 0, refused_word = 0;
    integer full_rise = 0, full_fall = 0, full_short = 0, empty_rise = 0, empty_fall = 0, empty_short = 0;
    integer both_flags = 0, no_flag = 0, same_edge = 0, same_edge_rw = 0, w_flying = 0, r_flying = 0;
    integer reset_words = 0, reset_full = 0, w_first = 0, r_first = 0, w_in_reset = 0, r_in_reset = 0;
    integer wmore = 0, rmore = 0;                            // by 2 to DEPTH - 1
    initial for (i = 0; i <= 2 * DEPTH; i = i + 1) begin
        write_at[i] = 0; read_at[i] = 0; wptr[i] = 0; rptr[i] = 0; wstep[i] = 0; rstep[i] = 0;
    end

    // The clock edge is looked at through a wire, so other blocks of the same moment may have
    // run before. Registers still show their old value: they change later in the same moment.
    reg      full_1 = 0, full_2 = 0, empty_1 = 1, empty_2 = 1;
    realtime w_edge = -1, r_edge = -1, w_done = -1, r_done = -1;
    reg [AW:0] step;
    always @(posedge wclk) begin
        w_edge = $realtime;
        if (w_edge == r_edge) same_edge = same_edge + 1;
        if (wrst) begin
            if (winc) w_in_reset = w_in_reset + 1;
            full_1 <= 0; full_2 <= 0;
        end else begin
            full_1 <= wfull; full_2 <= full_1;
            if (wfull && !full_1)             full_rise  = full_rise + 1;
            if (!wfull && full_1)             full_fall  = full_fall + 1;
            if (!wfull && full_1 && !full_2)  full_short = full_short + 1;
            if (wfull && rempty)              both_flags = both_flags + 1;
            if (!wfull && !rempty)            no_flag    = no_flag + 1;
            if (winc && wfull && words == DEPTH) refused_full = refused_full + 1;
            if (winc && wfull && words <  DEPTH) refused_room = refused_room + 1;
            if (winc && !wfull) begin
                write_at[words] = write_at[words] + 1;
                wptr[wbin] = wptr[wbin] + 1;
                w_done = $realtime;
                if (w_done == r_done) same_edge_rw = same_edge_rw + 1;
            end
            step = to_bin(`FIFO.rgray_cross) - to_bin(`FIFO.rgray_s1);
            rstep[step] = rstep[step] + 1;
            if (step >= 2 && step < DEPTH) rmore = rmore + 1;
            if (`FIFO.rgray_cross !== `FIFO.rgray) r_flying = r_flying + 1;
        end
    end
    always @(posedge rclk) begin
        r_edge = $realtime;
        if (w_edge == r_edge) same_edge = same_edge + 1;
        if (rrst) begin
            if (rinc) r_in_reset = r_in_reset + 1;
            empty_1 <= 1; empty_2 <= 1;
        end else begin
            empty_1 <= rempty; empty_2 <= empty_1;
            if (rempty && !empty_1)              empty_rise  = empty_rise + 1;
            if (!rempty && empty_1)              empty_fall  = empty_fall + 1;
            if (!rempty && empty_1 && !empty_2)  empty_short = empty_short + 1;
            if (rinc && rempty && words == 0)    refused_empty = refused_empty + 1;
            if (rinc && rempty && words != 0)    refused_word  = refused_word + 1;
            if (rinc && !rempty) begin
                read_at[words] = read_at[words] + 1;
                rptr[rbin] = rptr[rbin] + 1;
                r_done = $realtime;
                if (w_done == r_done) same_edge_rw = same_edge_rw + 1;
            end
            step = to_bin(`FIFO.wgray_cross) - to_bin(`FIFO.wgray_s1);
            wstep[step] = wstep[step] + 1;
            if (step >= 2 && step < DEPTH) wmore = wmore + 1;
            if (`FIFO.wgray_cross !== `FIFO.wgray) w_flying = w_flying + 1;
        end
    end

    wire any_rst = wrst | rrst;
    always @(posedge any_rst) begin
        if (words > 0)      reset_words = reset_words + 1;    // false while words is X
        if (wfull === 1'b1) reset_full  = reset_full + 1;
    end
    always @(negedge wrst) if (rrst) w_first = w_first + 1;
    always @(negedge rrst) if (wrst) r_first = r_first + 1;

`ifdef TX
    localparam [1:0] IDLE = 0, START = 1, DATA = 2, STOP = 3;
    wire [1:0] state = `TX.state;
    integer values [0:255], in_state [0:3], cut_in [0:3];
    integer frame_next = 0, frame_later = 0, withdrawn = 0, run_dry = 0, n_values = 0, idle_run = 1000;
    reg     offered = 0;
    initial begin
        for (i = 0; i < 256; i = i + 1) values[i] = 0;
        for (i = 0; i < 4; i = i + 1) begin in_state[i] = 0; cut_in[i] = 0; end
    end
    always @(posedge rclk) if (!rrst) begin
        in_state[state] = in_state[state] + 1;
        if (state != IDLE) idle_run <= 0;
        else begin
            idle_run <= idle_run + 1;
            if (!rempty) begin
                values[`TX.data] = values[`TX.data] + 1;
                if (idle_run == 0) frame_next = frame_next + 1;
                else if (rbin != 0) frame_later = frame_later + 1;
            end
        end
    end
    always @(posedge any_rst) if (^state !== 1'bx) cut_in[state] = cut_in[state] + 1;
    always @(posedge wclk) begin
        offered <= !wrst && `TOP.valid && !`TOP.ready;
        if (!wrst && offered && !`TOP.valid) withdrawn = withdrawn + 1;
    end
`endif

    final begin
        for (i = 0; i < DEPTH; i = i + 1)      $display("cov write_with_%0d_inside %0d", i, write_at[i]);
        for (i = 1; i <= DEPTH; i = i + 1)     $display("cov read_with_%0d_inside %0d", i, read_at[i]);
        for (i = 0; i < 2 * DEPTH; i = i + 1)  $display("cov write_at_pointer_%0d %0d", i, wptr[i]);
        for (i = 0; i < 2 * DEPTH; i = i + 1)  $display("cov read_at_pointer_%0d %0d", i, rptr[i]);
        $display("cov write_pointer_seen_standing_still %0d", wstep[0]);
        $display("cov write_pointer_seen_moving_by_one %0d", wstep[1]);
        $display("cov write_pointer_seen_moving_by_more %0d", wmore);
        $display("cov write_pointer_seen_moving_by_DEPTH %0d", wstep[DEPTH]);
        $display("cov read_pointer_seen_standing_still %0d", rstep[0]);
        $display("cov read_pointer_seen_moving_by_one %0d", rstep[1]);
        $display("cov read_pointer_seen_moving_by_more %0d", rmore);
        $display("cov read_pointer_seen_moving_by_DEPTH %0d", rstep[DEPTH]);
        $display("cov write_refused_when_full %0d", refused_full);
        $display("cov write_refused_with_room_inside %0d", refused_room);
        $display("cov read_refused_when_empty %0d", refused_empty);
        $display("cov read_refused_with_a_word_inside %0d", refused_word);
        $display("cov full_rises %0d", full_rise);
        $display("cov full_falls %0d", full_fall);
        $display("cov full_for_one_edge_only %0d", full_short);
        $display("cov empty_rises %0d", empty_rise);
        $display("cov empty_falls %0d", empty_fall);
        $display("cov empty_for_one_edge_only %0d", empty_short);
        $display("cov full_and_empty_both_high %0d", both_flags);
        $display("cov full_and_empty_both_low %0d", no_flag);
        $display("cov both_clocks_tick_together %0d", same_edge);
        $display("cov write_and_read_at_the_same_moment %0d", same_edge_rw);
        $display("cov write_pointer_sampled_while_a_bit_is_late %0d", w_flying);
        $display("cov read_pointer_sampled_while_a_bit_is_late %0d", r_flying);
        $display("cov reset_with_words_inside %0d", reset_words);
        $display("cov reset_while_full %0d", reset_full);
        $display("cov write_side_leaves_reset_first %0d", w_first);
        $display("cov read_side_leaves_reset_first %0d", r_first);
        $display("cov write_asked_in_reset %0d", w_in_reset);
        $display("cov read_asked_in_reset %0d", r_in_reset);
`ifdef TX
        for (i = 0; i < 256; i = i + 1) if (values[i] != 0) n_values = n_values + 1;
        $display("cov tx_idle %0d", in_state[IDLE]);
        $display("cov tx_start_bit %0d", in_state[START]);
        $display("cov tx_data_bits %0d", in_state[DATA]);
        $display("cov tx_stop_bit %0d", in_state[STOP]);
        $display("cov frame_right_after_a_frame %0d", frame_next);
        $display("cov frame_after_a_pause %0d", frame_later);
        $display("cov offer_taken_back_before_ready %0d", withdrawn);
        $display("cov reset_in_start_bit %0d", cut_in[START]);
        $display("cov reset_in_data_bits %0d", cut_in[DATA]);
        $display("cov reset_in_stop_bit %0d", cut_in[STOP]);
        $display("cov all_256_byte_values %0d", n_values == 256);
`endif
    end
endmodule
