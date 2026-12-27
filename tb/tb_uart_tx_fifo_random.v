// Second testbench for uart_tx_fifo, for what tb/tb_uart_tx_fifo.v never does (the list
// comes from tools/fifo_coverage.py). Run with `make fifo-random`.
//
// Each trial has new random clocks and a random sender that comes and goes, also with an
// offer that is taken back before `ready`. Every third trial is cut by a reset in the middle
// of the traffic, with bytes in the FIFO and a frame on the line. The two resets are released
// in both orders. In every fourth trial both sides run on the same clock edges.
//
// Checks: every byte that was taken comes out once, in order, and nothing else does; `ready`
// is low in reset and never x; no broken frame. After a cut trial the old bytes must be gone.
// Plusarg: +SEED=n
`timescale 1ns/1ps
module tb_uart_tx_fifo_random;
    parameter integer CPB    = 4;
    parameter integer AW     = 2;
    parameter integer TRIALS = 200;
    localparam integer DEPTH = 1 << AW;

    integer shalf = 5000, uhalf = 5000, sphase = 0, uphase = 0;     // picoseconds
    reg     sys_clk = 1'b0, uart_clk = 1'b0, run = 1'b0;
    always begin
        wait (run);
        #(sphase / 1000.0);
        while (run) begin
            sys_clk = 1'b1; #(shalf / 1000.0);
            sys_clk = 1'b0; #(shalf / 1000.0);
        end
    end
    always begin
        wait (run);
        #(uphase / 1000.0);
        while (run) begin
            uart_clk = 1'b1; #(uhalf / 1000.0);
            uart_clk = 1'b0; #(uhalf / 1000.0);
        end
    end

    reg        sys_rst = 1'b1, uart_rst = 1'b1, valid = 1'b0;
    reg  [7:0] data = 8'd0;
    wire       ready, line, rx_valid, rx_err;
    wire [7:0] rx_data;
    uart_tx_fifo #(.CLKS_PER_BIT(CPB), .AW(AW)) dut (
        .sys_clk(sys_clk), .sys_rst(sys_rst), .data(data), .valid(valid), .ready(ready),
        .uart_clk(uart_clk), .uart_rst(uart_rst), .tx(line));
    uart_rx #(.CLKS_PER_BIT(CPB)) rx (
        .clk(uart_clk), .rst(uart_rst), .rx(line), .data(rx_data), .valid(rx_valid),
        .frame_err(rx_err));

    integer   failures = 0, t = 0;
    task fail(input [8*48-1:0] what);
        begin
            failures = failures + 1;
            if (failures <= 5) $display("FAIL (trial %0d, t=%0t): %0s", t, $time, what);
            if (failures == 5) begin
                $display("FAILED: uart_tx_fifo random, stopped after 5 failures (AW=%0d, CPB=%0d)", AW, CPB);
                $finish;
            end
        end
    endtask

    // ---- the reference -------------------------------------------------------
    reg [7:0] taken [0:1023];
    integer   n_taken = 0, n_out = 0, target = 0, total = 0;
    always @(posedge sys_clk) begin
        if (sys_rst && ready !== 1'b0) fail("ready is not low in reset");
        if (ready === 1'bx)            fail("ready is not 0 or 1");     // `if (ready)` takes x for 0
        if (valid && ready) begin
            taken[n_taken] = data;
            n_taken = n_taken + 1;
        end
    end
    always @(posedge uart_clk) if (!uart_rst) begin
        if (rx_err) fail("broken frame");
        if (rx_valid) begin
            if (n_out >= n_taken)                fail("a byte that was never sent");
            else if (rx_data !== taken[n_out])   fail("wrong byte: lost, repeated or changed");
            n_out = n_out + 1;
            total = total + 1;
        end
    end

    // ---- the sender: changes on the falling edge, also during reset ---------------
    integer sseed, percent = 100;
    always @(negedge sys_clk) begin
        valid <= (n_taken < target) && ($dist_uniform(sseed, 1, 100) <= percent);
        data  <= $dist_uniform(sseed, 0, 255);
    end

    // ---- the trials --------------------------------------------------------------
    integer seed, waited, limit, cuts = 0;
    initial begin
        if (!$value$plusargs("SEED=%d", seed)) seed = 1;
        sseed = seed + 1000;
        for (t = 0; t < TRIALS; t = t + 1) begin
            shalf  = $dist_uniform(seed, 1000, 20000);
            uhalf  = $dist_uniform(seed, 1000, 20000);
            sphase = $dist_uniform(seed, 0, 2 * shalf);
            uphase = $dist_uniform(seed, 0, 2 * uhalf);
            if (t % 4 == 0) begin uhalf = shalf; uphase = sphase; end
            case ($dist_uniform(seed, 0, 3))
                0: percent = 2;
                1: percent = 10;
                2: percent = 50;
                default: percent = 100;
            endcase
            sys_rst = 1'b1; uart_rst = 1'b1;
            n_taken = 0; n_out = 0;
            target  = DEPTH + $dist_uniform(seed, 1, 2 * DEPTH);
            run = 1'b1;
            repeat (5) @(negedge sys_clk);
            repeat (5) @(negedge uart_clk);
            if (t % 2) begin
                @(negedge uart_clk) uart_rst = 1'b0;
                @(negedge sys_clk)  sys_rst  = 1'b0;
            end else begin
                @(negedge sys_clk)  sys_rst  = 1'b0;
                @(negedge uart_clk) uart_rst = 1'b0;
            end

            limit  = 100000;
            waited = 0;
            if (t % 3 == 2) begin
                // cut the traffic: wait for some bytes on the line, then for a random moment
                while (!(n_out >= 1 && n_taken > n_out) && n_out < target && waited < limit) begin
                    @(negedge uart_clk);
                    waited = waited + 1;
                end
                repeat ($dist_uniform(seed, 0, 12 * CPB)) @(negedge uart_clk);
                cuts = cuts + 1;
            end else begin
                while ((n_taken < target || n_out < n_taken) && waited < limit) begin
                    @(negedge uart_clk);
                    waited = waited + 1;
                end
                repeat (12 * CPB) @(negedge uart_clk);       // room for a frame too many
                if (n_out != n_taken) fail("bytes in and bytes out do not match");
            end
            if (waited == limit) fail("timeout: not every byte came out");
            // the resets rise here. The clocks go on, so both sides see them
            target = 0;
            sys_rst = 1'b1; uart_rst = 1'b1;
            repeat (3) @(negedge sys_clk);
            repeat (3) @(negedge uart_clk);
            run = 1'b0;
            #100;
        end
        if (failures == 0)
            $display("ALL PASSED: uart_tx_fifo random (AW=%0d, CPB=%0d), %0d trials, %0d cut by a reset, %0d bytes out",
                     AW, CPB, TRIALS, cuts, total);
        else
            $display("FAILED: uart_tx_fifo random, %0d failures (AW=%0d, CPB=%0d)", failures, AW, CPB);
        $finish;
    end
endmodule
