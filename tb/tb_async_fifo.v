// Self-checking testbench for async_fifo. Run with `make fifo-sim`.
//
// Each trial picks two new random clock periods (2 ns to 40 ns), random start phases
// and random stall rates, resets the FIFO and pushes WORDS random words through it.
// The testbench keeps its own list of what was accepted and checks that
//   - every word comes out once, unchanged and in order,
//   - no write is accepted into a full FIFO, no read is accepted from an empty one,
//   - a flag is only late by the crossing time: empty must drop soon after a word is
//     written, full must drop soon after a word is read,
//   - every word arrives before a time limit, and the FIFO ends empty.
//
// Plusargs: +SEED=n picks the random sequence.
//           +SKEW gives every bit of the two crossing pointer buses its own random
//           wire delay, new on every change, shorter than one period of the clock
//           that launches it. Plain zero-delay simulation moves all bits at once.
// Parameter DELAY_PERIODS (normally 1) is that limit in launching clock periods.
// Set it to 2 to see Gray code stop working when the wires are too slow.
`timescale 1ns/1ps
module tb_async_fifo;
    parameter integer AW     = 4;
    parameter integer TRIALS = 100;
    parameter integer WORDS  = 200;          // words per trial
    parameter integer DELAY_PERIODS = 1;     // longest wire delay with +SKEW
    localparam integer DEPTH = 1 << AW;

    // ---- clocks: half periods and start phases in picoseconds --------------
    integer whalf = 5000, rhalf = 5000, wphase = 0, rphase = 0;
    reg     wclk = 1'b0, rclk = 1'b0;
    reg     run = 1'b0;

    always begin
        wait (run);
        #(wphase / 1000.0);
        while (run) begin
            wclk = 1'b1; #(whalf / 1000.0);
            wclk = 1'b0; #(whalf / 1000.0);
        end
    end
    always begin
        wait (run);
        #(rphase / 1000.0);
        while (run) begin
            rclk = 1'b1; #(rhalf / 1000.0);
            rclk = 1'b0; #(rhalf / 1000.0);
        end
    end

    // ---- the FIFO ----------------------------------------------------------
    reg        wrst = 1'b1, rrst = 1'b1, winc = 1'b0, rinc = 1'b0;
    reg  [7:0] wdata = 8'd0;
    wire       wfull, rempty;
    wire [7:0] rdata;

    async_fifo #(.WIDTH(8), .AW(AW)) dut (
        .wclk(wclk), .wrst(wrst), .winc(winc), .wdata(wdata), .wfull(wfull),
        .rclk(rclk), .rrst(rrst), .rinc(rinc), .rdata(rdata), .rempty(rempty));

    // ---- wire delay on the crossing buses (+SKEW) --------------------------
    // The delay of each bit is 0 to (DELAY_PERIODS source clock periods - 1 ps).
    integer    dseed;
    reg [AW:0] wgray_late, rgray_late;
    genvar b;
    generate
        for (b = 0; b <= AW; b = b + 1) begin : wire_delay
            always @(dut.wgray[b])
                wgray_late[b] <= #($dist_uniform(dseed, 0, DELAY_PERIODS * 2 * whalf - 1) / 1000.0) dut.wgray[b];
            always @(dut.rgray[b])
                rgray_late[b] <= #($dist_uniform(dseed, 0, DELAY_PERIODS * 2 * rhalf - 1) / 1000.0) dut.rgray[b];
        end
    endgenerate

    // ---- checks ------------------------------------------------------------
    integer seed, failures = 0;
    integer wr_n, rd_n;                       // accepted writes and reads, this trial
    integer total_wr = 0, total_rd = 0;
    integer refused_full = 0, refused_empty = 0;
    reg [7:0] sent [0:WORDS-1];
    real      sent_at [0:WORDS-1], read_at [0:WORDS-1];   // when each word went in and out
    real      tw, tr;                                     // clock periods in ns
    integer   t;

    task fail(input [8*64-1:0] what);
        begin
            failures = failures + 1;
            if (failures <= 5) $display("FAIL (trial %0d, t=%0t): %0s", t, $time, what);
            if (failures >= 20) begin
                $display("FAILED: stopped after %0d failures (AW=%0d)", failures, AW);
                $finish;
            end
        end
    endtask

    // Flags may be pessimistic for a while: the pointer needs up to DELAY_PERIODS
    // periods of its own clock on the wire and three edges of the other clock.
    // Allow four edges.
    always @(posedge wclk) if (!wrst) begin
        if (wfull && (wr_n - rd_n < DEPTH)) begin
            if (wr_n < DEPTH)                              fail("full although the FIFO was never filled");
            else if ($realtime - read_at[wr_n - DEPTH] > DELAY_PERIODS * tr + 4 * tw)
                                                           fail("full stays high although there is room");
        end
        if (winc && wfull) refused_full = refused_full + 1;
        if (winc && !wfull) begin
            if (wr_n - rd_n >= DEPTH) fail("overflow: a write was accepted into a full FIFO");
            if (wr_n < WORDS) begin
                sent[wr_n] = wdata;
                sent_at[wr_n] = $realtime;
            end
            wr_n = wr_n + 1;
            total_wr = total_wr + 1;
        end
    end

    always @(posedge rclk) if (!rrst) begin
        if (rempty && (wr_n - rd_n > 0) && ($realtime - sent_at[rd_n] > DELAY_PERIODS * tw + 4 * tr))
            fail("empty stays high although there is a word");
        if (rinc && rempty) refused_empty = refused_empty + 1;
        if (rinc && !rempty) begin
            if (wr_n - rd_n <= 0)        fail("underflow: a read was accepted from an empty FIFO");
            else if (rdata !== sent[rd_n]) fail("wrong word: lost, repeated or out of order");
            if (rd_n < WORDS) read_at[rd_n] = $realtime;
            rd_n = rd_n + 1;
            total_rd = total_rd + 1;
        end
    end

    // ---- random requests, changed on the falling edge ----------------------
    // Requests keep coming while the FIFO is full or empty: it has to refuse them.
    integer wseed, rseed, wpct = 100, rpct = 100;
    always @(negedge wclk) begin
        winc  <= !wrst && (wr_n < WORDS) && ($dist_uniform(wseed, 1, 100) <= wpct);
        wdata <= $dist_uniform(wseed, 0, 255);
    end
    always @(negedge rclk)
        rinc <= !rrst && ($dist_uniform(rseed, 1, 100) <= rpct);

    // ---- the run -----------------------------------------------------------
    integer cseed, waited, limit;
    real    ratio, ratio_min, ratio_max;

    initial begin
        if (!$value$plusargs("SEED=%d", seed)) seed = 1;
        cseed = seed; wseed = seed + 1000; rseed = seed + 2000; dseed = seed + 3000;
        ratio_min = 1000.0; ratio_max = 0.0;
        if ($test$plusargs("SKEW")) begin
            force dut.wgray_cross = wgray_late;
            force dut.rgray_cross = rgray_late;
        end

        for (t = 0; t < TRIALS; t = t + 1) begin
            whalf  = $dist_uniform(cseed, 1000, 20000);
            rhalf  = $dist_uniform(cseed, 1000, 20000);
            wpct   = $dist_uniform(cseed, 10, 100);
            rpct   = $dist_uniform(cseed, 10, 100);
            // three fixed cases first: fast writer, fast reader, almost equal clocks
            if (t == 0) begin whalf = 1000;  rhalf = 20000; wpct = 100; rpct = 100; end
            if (t == 1) begin whalf = 20000; rhalf = 1000;  wpct = 100; rpct = 100; end
            if (t == 2) begin whalf = 5000;  rhalf = 5001;  wpct = 100; rpct = 100; end
            wphase = $dist_uniform(cseed, 0, 2 * whalf);
            rphase = $dist_uniform(cseed, 0, 2 * rhalf);
            tw     = 2.0 * whalf / 1000.0;
            tr     = 2.0 * rhalf / 1000.0;
            ratio  = (1.0 * rhalf) / whalf;               // write frequency / read frequency
            if (ratio < ratio_min) ratio_min = ratio;
            if (ratio > ratio_max) ratio_max = ratio;

            wrst = 1'b1; rrst = 1'b1; winc = 1'b0; rinc = 1'b0;
            wr_n = 0; rd_n = 0;
            run = 1'b1;
            repeat (5) @(negedge wclk);
            repeat (5) @(negedge rclk);
            @(negedge wclk) wrst = 1'b0;
            @(negedge rclk) rrst = 1'b0;

            // the limit is several times what the stall rates need
            limit = 8 * WORDS * (100 / rpct + 1 + (100 / wpct + 1) * (whalf / rhalf + 1));
            waited = 0;
            while (rd_n < WORDS && waited < limit) begin
                @(negedge rclk);
                waited = waited + 1;
            end
            if (rd_n < WORDS) begin
                fail("timeout: not every word arrived");
                $display("FAILED: the FIFO got stuck (AW=%0d)", AW);
                $finish;
            end
            repeat (8) @(negedge rclk);
            repeat (8) @(negedge wclk);
            if (wr_n != WORDS || rd_n != WORDS) fail("writes and reads do not match");
            if (rempty !== 1'b1)                fail("not empty after every word was read");
            if (wfull !== 1'b0)                 fail("still full after every word was read");
            run = 1'b0;
            #100;
        end

        if (refused_full == 0)  fail("the test never reached full");
        if (refused_empty == 0) fail("the test never reached empty");

        $display("info: %0d trials, %0d words written, %0d read, seed %0d",
                 TRIALS, total_wr, total_rd, seed);
        $display("info: write/read clock frequency ratio from %0.3f to %0.3f", ratio_min, ratio_max);
        $display("info: %0d writes refused while full, %0d reads refused while empty",
                 refused_full, refused_empty);
        if (failures == 0)
            $display("ALL PASSED (AW=%0d, %0s)", AW,
                     $test$plusargs("SKEW") ? "random wire delay" : "zero delay");
        else
            $display("FAILED with %0d failures (AW=%0d)", failures, AW);
        $finish;
    end
endmodule
