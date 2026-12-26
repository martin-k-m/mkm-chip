// Self-checking testbench for uart_tx and uart_rx.
// Run with the Makefile: `make sim`. It prints "ALL PASSED n checks" at the end or
// "FAILED k of n checks". Every check that fails prints a line starting with FAIL.
//
// CPB (clocks per bit) is a parameter so the same tests run at several bit widths.
`timescale 1ns/1ps
module tb_uart;
    parameter integer CPB = 16;

    reg clk = 1'b0;
    reg rst = 1'b1;
    always #5 clk = ~clk;

    // transmitter under test
    reg  [7:0] tx_data = 8'd0;
    reg        tx_valid = 1'b0;
    wire       tx_ready;
    wire       tx_line;
    uart_tx #(.CLKS_PER_BIT(CPB)) dut_tx (
        .clk(clk), .rst(rst), .data(tx_data), .valid(tx_valid), .ready(tx_ready), .tx(tx_line));

    // receiver under test: its input is `rx_line`, driven by the testbench or by the transmitter
    reg        rx_from_tx = 1'b0;     // 1: the receiver listens to the transmitter
    reg        rx_drive = 1'b1;       // the line when the testbench drives it
    wire       rx_line = rx_from_tx ? tx_line : rx_drive;
    wire [7:0] rx_data;
    wire       rx_valid;
    wire       rx_err;
    uart_rx #(.CLKS_PER_BIT(CPB)) dut_rx (
        .clk(clk), .rst(rst), .rx(rx_line), .data(rx_data), .valid(rx_valid), .frame_err(rx_err));

    // ---- bookkeeping -------------------------------------------------------
    integer checks = 0;
    integer failures = 0;
    task check(input cond, input [8*64-1:0] what);
        begin
            checks = checks + 1;
            if (!cond) begin
                failures = failures + 1;
                $display("FAIL (CPB=%0d, t=%0t): %0s", CPB, $time, what);
            end
        end
    endtask

    // everything the receiver delivers is logged here
    reg [7:0] got [0:4095];
    integer   got_n = 0;
    integer   err_n = 0;
    always @(posedge clk) begin
        if (rx_valid) begin
            got[got_n % 4096] = rx_data;
            got_n = got_n + 1;
        end
        if (rx_err) err_n = err_n + 1;
    end

    task wait_clks(input integer n);
        integer i;
        begin
            for (i = 0; i < n; i = i + 1) @(posedge clk);
        end
    endtask

    // offer one byte to the transmitter and wait until it has been taken
    task tx_send(input [7:0] b);
        begin
            @(negedge clk);
            tx_data = b;
            tx_valid = 1'b1;
            @(posedge clk);
            while (!tx_ready) @(posedge clk);
            // the byte was taken on this edge (valid and ready were both 1)
            @(negedge clk);
            tx_valid = 1'b0;
        end
    endtask

    // drive a raw frame on rx_drive with its own bit width; stop level is a parameter
    task drive_frame(input [7:0] b, input integer bit_clks, input stop_level);
        integer i;
        begin
            rx_from_tx = 1'b0;
            @(negedge clk); rx_drive = 1'b0; wait_clks(bit_clks);
            for (i = 0; i < 8; i = i + 1) begin
                @(negedge clk); rx_drive = b[i]; wait_clks(bit_clks);
            end
            @(negedge clk); rx_drive = stop_level; wait_clks(bit_clks);
            @(negedge clk); rx_drive = 1'b1;
        end
    endtask

    task reset_dut;
        begin
            rst = 1'b1; rx_drive = 1'b1; rx_from_tx = 1'b0; tx_valid = 1'b0;
            wait_clks(4);
            @(negedge clk); rst = 1'b0;
            wait_clks(4);
            got_n = 0; err_n = 0;
        end
    endtask

    // ---- test 1: the transmitter's waveform, checked without the receiver ----
    task test_tx_waveform(input [7:0] b);
        integer i;
        reg [7:0] seen;
        begin
            reset_dut;
            check(tx_line == 1'b1, "tx idles high");
            check(tx_ready == 1'b1, "tx ready when idle");
            fork
                tx_send(b);
                begin : watch
                    // wait for the start bit, then sample in the middle of every bit
                    while (tx_line !== 1'b0) @(posedge clk);
                    wait_clks(CPB / 2);
                    check(tx_line == 1'b0, "start bit is low");
                    for (i = 0; i < 8; i = i + 1) begin
                        wait_clks(CPB);
                        seen[i] = tx_line;
                    end
                    wait_clks(CPB);
                    check(tx_line == 1'b1, "stop bit is high");
                    check(seen == b, "data bits arrive LSB first");
                end
            join
            // the frame is exactly 10 bits long: ready returns at the end of the stop bit
            wait_clks(CPB);
            check(tx_ready == 1'b1, "tx ready again after the frame");
            check(tx_line == 1'b1, "tx idles high after the frame");
        end
    endtask

    task test_tx_length;
        integer n;
        begin
            reset_dut;
            @(negedge clk); tx_data = 8'h55; tx_valid = 1'b1;
            @(negedge clk); tx_valid = 1'b0;        // taken on the edge between
            n = 1;
            while (!tx_ready) begin @(posedge clk); n = n + 1; end
            check(n >= 10 * CPB - 1 && n <= 10 * CPB + 2, "a frame lasts 10 bit times");
        end
    endtask

    task test_tx_ignores_valid_while_busy;
        begin
            reset_dut;
            rx_from_tx = 1'b1;
            @(negedge clk); tx_data = 8'hA5; tx_valid = 1'b1;
            @(negedge clk); tx_data = 8'h5A;                 // changed while busy, valid still high
            wait_clks(3 * CPB);
            check(tx_ready == 1'b0, "tx busy mid frame");
            @(negedge clk); tx_valid = 1'b0;
            wait_clks(12 * CPB);
            check(got[0] == 8'hA5, "the byte taken was the one offered first");
            check(got_n == 1, "only one byte was sent");
        end
    endtask

    // ---- test 2: every byte value through tx -> rx ---------------------------
    task test_all_bytes;
        integer v;
        reg ok;
        begin
            reset_dut;
            rx_from_tx = 1'b1;
            ok = 1'b1;
            for (v = 0; v < 256; v = v + 1) begin
                tx_send(v[7:0]);
            end
            wait_clks(11 * CPB);       // the last frame is still on the line when tx_send returns
            check(got_n == 256, "256 bytes received");
            for (v = 0; v < 256; v = v + 1) begin
                if (got[v] !== v[7:0]) ok = 1'b0;
            end
            check(ok, "every byte value arrives unchanged and in order");
            check(err_n == 0, "no framing errors on a clean line");
        end
    endtask

    // ---- test 3: a framing error, then recovery ------------------------------
    task test_frame_error_and_recovery;
        begin
            reset_dut;
            drive_frame(8'h3C, CPB, 1'b0);       // stop bit is low
            wait_clks(2 * CPB);
            check(got_n == 0, "a frame with a low stop bit delivers no byte");
            check(err_n == 1, "and raises frame_err once");
            drive_frame(8'hC3, CPB, 1'b1);       // a good frame right after
            wait_clks(2 * CPB);
            check(got_n == 1 && got[0] == 8'hC3, "the next good frame is received");
            check(err_n == 1, "no new error");
        end
    endtask

    // ---- test 3b: a low stop bit in the middle of traffic, or before an idle line --
    // Only the frame with the low stop bit may be lost. `gap` high clocks follow every
    // frame. A byte of 0 with a low stop bit is a break: see test 3c.
    task drive_exact(input [7:0] b, input stop_level, input integer gap);
        integer i;
        begin
            rx_from_tx = 1'b0;
            rx_drive = 1'b0; repeat (CPB) @(negedge clk);
            for (i = 0; i < 8; i = i + 1) begin rx_drive = b[i]; repeat (CPB) @(negedge clk); end
            rx_drive = stop_level; repeat (CPB) @(negedge clk);
            if (gap > 0) begin rx_drive = 1'b1; repeat (gap) @(negedge clk); end
        end
    endtask

    task test_low_stop_bit_in_traffic(input integer gap, input integer step);
        integer v, wrong, extra;
        begin
            wrong = 0; extra = 0;
            for (v = 1; v < 256; v = v + step) begin
                reset_dut;
                @(negedge clk);
                drive_exact(8'hA6, 1'b1, gap);
                drive_exact(v[7:0], 1'b0, gap);          // the bad one
                drive_exact(~v[7:0], 1'b1, gap);
                drive_exact(8'h35, 1'b0, gap);           // and another
                drive_exact(v[7:0], 1'b1, gap);
                drive_exact(8'h00, 1'b1, gap);
                rx_drive = 1'b1; wait_clks(12 * CPB);
                if (!(got[0] === 8'hA6 && got[1] === ~v[7:0] && got[2] === v[7:0] && got[3] === 8'h00)) wrong = wrong + 1;
                if (got_n != 4 || err_n != 2) extra = extra + 1;
            end
            check(wrong == 0, "every good frame around a low stop bit is received");
            check(extra == 0, "and nothing else: no byte that was not sent, one error for each");
        end
    endtask

    task test_low_stop_bit_then_idle;
        integer v, low, wrong;
        begin
            for (low = CPB; low <= CPB + CPB / 4; low = low + (CPB + 7) / 8) begin
                wrong = 0;
                for (v = 0; v < 256; v = v + 1) begin
                    reset_dut;
                    @(negedge clk);
                    drive_exact(v[7:0], 1'b0, 0);
                    repeat (low - CPB) @(negedge clk);
                    rx_drive = 1'b1; wait_clks(12 * CPB);
                    if (got_n != 0 || err_n != 1) wrong = wrong + 1;
                end
                check(wrong == 0, "a low stop bit before an idle line gives one error and no byte");
            end
        end
    endtask

    // ---- test 3d: the same with a sender whose clock is off ---------------------
    // After a low stop bit there is no edge to measure from, so the error adds up
    // over two frames. `w` is the sender's bit time in clocks.
    task drive_wide(input [7:0] b, input stop_level, input integer w);
        integer i;
        begin
            rx_from_tx = 1'b0;
            rx_drive = 1'b0; repeat (w) @(negedge clk);
            for (i = 0; i < 8; i = i + 1) begin rx_drive = b[i]; repeat (w) @(negedge clk); end
            rx_drive = stop_level; repeat (w) @(negedge clk);
        end
    endtask

    task test_low_stop_bit_other_clock(input integer w);
        integer v, wrong;
        begin
            wrong = 0;
            for (v = 1; v < 256; v = v + 1) begin
                reset_dut;
                @(negedge clk);
                drive_wide(8'hA6, 1'b1, w);
                drive_wide(v[7:0], 1'b0, w);
                drive_wide(~v[7:0], 1'b1, w);
                drive_wide(v[7:0], 1'b1, w);
                rx_drive = 1'b1; wait_clks(12 * CPB);
                if (!(got_n == 3 && err_n == 1 && got[0] === 8'hA6 && got[1] === ~v[7:0] && got[2] === v[7:0])) wrong = wrong + 1;
            end
            check(wrong == 0, "a sender 2 % off is read right after a low stop bit");
        end
    endtask

    // ---- test 3c: a break: the line is low for a whole frame or longer ----------
    // One error, no byte, wherever the line goes high again.
    task test_break;
        integer low;
        begin
            for (low = 10 * CPB; low <= 32 * CPB; low = low + (CPB + 7) / 8) begin
                reset_dut;
                @(negedge clk); rx_drive = 1'b0; repeat (low) @(negedge clk);
                rx_drive = 1'b1; wait_clks(24 * CPB);
                check(got_n == 0, "a break delivers no byte, also not later");
                check(err_n == 1, "a break raises frame_err once");
                drive_frame(8'hC3, CPB, 1'b1);
                wait_clks(2 * CPB);
                check(got_n == 1 && got[0] == 8'hC3, "a good frame after a break is received");
            end
        end
    endtask

    // ---- test 4: a glitch on an idle line is not a start bit ----------------
    task test_glitch_rejected;
        begin
            reset_dut;
            @(negedge clk); rx_drive = 1'b0;
            wait_clks(CPB / 4);                  // far shorter than half a bit
            @(negedge clk); rx_drive = 1'b1;
            wait_clks(12 * CPB);
            check(got_n == 0, "a short glitch delivers no byte");
            check(err_n == 0, "a short glitch raises no error");
            drive_frame(8'h81, CPB, 1'b1);
            wait_clks(2 * CPB);
            check(got_n == 1 && got[0] == 8'h81, "a frame after the glitch is received");
        end
    endtask

    // ---- test 5: an idle line gives nothing ----------------------------------
    task test_idle_line;
        begin
            reset_dut;
            wait_clks(30 * CPB);
            check(got_n == 0 && err_n == 0, "an idle high line gives nothing");
        end
    endtask

    // ---- test 6: back-to-back frames with at most one clock between them -----------------------------
    task test_back_to_back;
        integer i;
        reg ok;
        reg [7:0] pat [0:7];
        begin
            reset_dut;
            pat[0] = 8'h00; pat[1] = 8'hFF; pat[2] = 8'h55; pat[3] = 8'hAA;
            pat[4] = 8'h01; pat[5] = 8'h80; pat[6] = 8'h7E; pat[7] = 8'hE7;
            rx_from_tx = 1'b1;
            for (i = 0; i < 8; i = i + 1) tx_send(pat[i]);
            wait_clks(11 * CPB);
            ok = (got_n == 8);
            for (i = 0; i < 8; i = i + 1) if (got[i] !== pat[i]) ok = 1'b0;
            check(ok, "eight frames with at most one clock between them arrive intact");
        end
    endtask

    // ---- test 7: reset in the middle of a frame ------------------------------
    task test_reset_mid_frame;
        begin
            reset_dut;
            rx_from_tx = 1'b1;
            @(negedge clk); tx_data = 8'hF0; tx_valid = 1'b1;
            @(negedge clk); tx_valid = 1'b0;
            wait_clks(4 * CPB);
            rst = 1'b1; wait_clks(2); @(negedge clk); rst = 1'b0;
            wait_clks(2);
            check(tx_line == 1'b1, "tx line is high after reset");
            check(tx_ready == 1'b1, "tx is ready after reset");
            wait_clks(12 * CPB);
            check(got_n == 0, "the cut-off frame is not delivered");
            tx_send(8'h42);
            wait_clks(11 * CPB);
            check(got_n == 1 && got[0] == 8'h42, "works again after the reset");
        end
    endtask

    // ---- test 8: how far can the sender's clock be off? ----------------------
    // Drive the receiver with bit widths from at least 88 % to at least 112 % of CPB
    // (rounded outward, so a width above CPB is sent even at 4 clocks per bit) and
    // send all 256 byte values at each width. One byte is not enough: how late a
    // sample can be depends on whether the next bit differs, so it depends on the data.
    // Required: every byte right within +-3 %, and within +-5 % from 100 clocks per bit.
    localparam integer LIMIT_B2B_LO = 4;
    integer wide_lo, wide_hi;
    task test_clock_tolerance;
        integer w, v, wrong, limit;
        begin
            wide_lo = 0; wide_hi = 0;
            limit = (CPB >= 100) ? 5 : 3;
            for (w = (CPB * 88) / 100; w <= (CPB * 112 + 99) / 100; w = w + 1) begin
                wrong = 0;
                for (v = 0; v < 256; v = v + 1) begin
                    reset_dut;
                    drive_frame(v[7:0], w, 1'b1);
                    wait_clks(3 * CPB);
                    if (!(got_n == 1 && got[0] === v[7:0] && err_n == 0)) wrong = wrong + 1;
                end
                $display("info sweep (CPB=%0d): width %0d clocks, %0d of 256 bytes wrong", CPB, w, wrong);
                if (wrong == 0) begin
                    if (wide_lo == 0) wide_lo = w;
                    wide_hi = w;
                end
                if (w * 100 >= CPB * (100 - limit) && w * 100 <= CPB * (100 + limit))
                    check(wrong == 0, "all 256 bytes are read right inside the tolerance limit");
            end
            $display("info (CPB=%0d): isolated frames: widths %0d to %0d clocks read all 256 bytes right (%0d to %0d percent)",
                CPB, wide_lo, wide_hi, (wide_lo * 100) / CPB, (wide_hi * 100) / CPB);
        end
    endtask

    // ---- test 9: the same with no idle time between frames -------------------
    // All 256 bytes in one stream: each start bit follows the stop bit directly.
    // Required: +-3 %, and from 100 clocks per bit -4 % to +5 %. The narrow side is
    // tighter: at 95 clocks the stop sample already falls in the next start bit.
    task drive_stream(input integer bit_clks);
        integer v, i;
        reg [9:0] frame;
        begin
            rx_from_tx = 1'b0;
            @(negedge clk);
            for (v = 0; v < 256; v = v + 1) begin
                frame = {1'b1, v[7:0], 1'b0};              // stop, data, start
                for (i = 0; i < 10; i = i + 1) begin
                    rx_drive = frame[i];
                    repeat (bit_clks) @(negedge clk);
                end
            end
        end
    endtask

    task test_clock_tolerance_back_to_back;
        integer w, v, right, limit_lo, limit_hi;
        begin
            wide_lo = 0; wide_hi = 0;
            limit_lo = (CPB >= 100) ? LIMIT_B2B_LO : 3;
            limit_hi = (CPB >= 100) ? 5 : 3;
            for (w = (CPB * 88) / 100; w <= (CPB * 112 + 99) / 100; w = w + 1) begin
                reset_dut;
                drive_stream(w);
                wait_clks(12 * CPB);
                right = 0;
                for (v = 0; v < 256 && v < got_n; v = v + 1) if (got[v] === v[7:0]) right = right + 1;
                $display("info stream (CPB=%0d): width %0d clocks, %0d of 256 bytes right, %0d delivered, %0d framing errors",
                    CPB, w, right, got_n, err_n);
                if (right == 256 && got_n == 256 && err_n == 0) begin
                    if (wide_lo == 0) wide_lo = w;
                    wide_hi = w;
                end
                if (w * 100 >= CPB * (100 - limit_lo) && w * 100 <= CPB * (100 + limit_hi))
                    check(right == 256 && got_n == 256 && err_n == 0, "back-to-back frames are read right inside the tolerance limit");
            end
            $display("info (CPB=%0d): back-to-back frames: widths %0d to %0d clocks read all 256 bytes right (%0d to %0d percent)",
                CPB, wide_lo, wide_hi, (wide_lo * 100) / CPB, (wide_hi * 100) / CPB);
        end
    endtask

    // ---- the run -----------------------------------------------------------
    initial begin
        wait_clks(3);
        test_tx_waveform(8'h00);
        test_tx_waveform(8'hFF);
        test_tx_waveform(8'hB5);
        test_tx_length;
        test_tx_ignores_valid_while_busy;
        test_all_bytes;
        test_frame_error_and_recovery;
        test_low_stop_bit_in_traffic(0, 1);      // back to back, every byte but 0
        test_low_stop_bit_in_traffic(1, 13);
        test_low_stop_bit_in_traffic(CPB / 2, 13);
        test_low_stop_bit_in_traffic(CPB, 13);
        test_low_stop_bit_then_idle;
        if (CPB >= 100) begin
            test_low_stop_bit_other_clock(CPB - CPB / 50);
            test_low_stop_bit_other_clock(CPB + CPB / 50);
        end
        test_break;
        test_glitch_rejected;
        test_idle_line;
        test_back_to_back;
        test_reset_mid_frame;
        test_clock_tolerance;
        test_clock_tolerance_back_to_back;
        if (failures == 0) $display("ALL PASSED %0d checks (CPB=%0d)", checks, CPB);
        else               $display("FAILED %0d of %0d checks (CPB=%0d)", failures, checks, CPB);
        $finish;
    end

    // a hung testbench must not hang the machine
    initial begin
        #400000000;
        $display("FAILED: testbench timed out (CPB=%0d)", CPB);
        $finish;
    end
endmodule
