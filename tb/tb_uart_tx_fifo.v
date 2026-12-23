// Testbench for uart_tx_fifo: all 256 byte values go in on a 100 MHz system clock,
// cross the FIFO, leave the UART pin on another clock and are read back by uart_rx.
// Run with `make fifo-sim`.
`timescale 1ns/1ps
module tb_uart_tx_fifo;
    parameter integer CPB        = 8;
    parameter integer UART_HALF  = 33900;   // half period of uart_clk in ps (about 14.7 MHz)
    parameter integer UART_PHASE = 2700;    // ps

    reg sys_clk = 1'b0, uart_clk = 1'b0;
    always #5 sys_clk = ~sys_clk;
    initial begin
        #(UART_PHASE / 1000.0);
        forever #(UART_HALF / 1000.0) uart_clk = ~uart_clk;
    end

    reg        sys_rst = 1'b1, uart_rst = 1'b1;
    reg  [7:0] data = 8'd0;
    reg        valid = 1'b0;
    wire       ready, line;
    wire [7:0] rx_data;
    wire       rx_valid, rx_err;

    uart_tx_fifo #(.CLKS_PER_BIT(CPB), .AW(4)) dut (
        .sys_clk(sys_clk), .sys_rst(sys_rst), .data(data), .valid(valid), .ready(ready),
        .uart_clk(uart_clk), .uart_rst(uart_rst), .tx(line));
    uart_rx #(.CLKS_PER_BIT(CPB)) rx (
        .clk(uart_clk), .rst(uart_rst), .rx(line), .data(rx_data), .valid(rx_valid),
        .frame_err(rx_err));

    integer got = 0, errors = 0, stalls = 0;
    always @(posedge uart_clk) if (!uart_rst) begin
        if (rx_valid) begin
            if (rx_data !== got[7:0]) errors = errors + 1;
            got = got + 1;
        end
        if (rx_err) errors = errors + 1;
    end
    always @(posedge sys_clk) if (!sys_rst && valid && !ready) stalls = stalls + 1;

    integer v;
    initial begin
        repeat (8) @(negedge uart_clk);
        @(negedge sys_clk) sys_rst = 1'b0;
        @(negedge uart_clk) uart_rst = 1'b0;

        // offer bytes as fast as the FIFO takes them
        for (v = 0; v < 256; v = v + 1) begin
            @(negedge sys_clk);
            data = v[7:0];
            valid = 1'b1;
            @(posedge sys_clk);
            while (!ready) @(posedge sys_clk);   // taken on the edge where both are 1
        end
        @(negedge sys_clk) valid = 1'b0;

        // 16 bytes can still be queued, plus one on the line
        repeat (20 * 11 * CPB) @(posedge uart_clk);

        if (got == 256 && errors == 0 && stalls > 0)
            $display("ALL PASSED: uart_tx_fifo, 256 bytes in order, sender held back %0d sys_clk cycles", stalls);
        else
            $display("FAILED: uart_tx_fifo, %0d bytes, %0d errors, %0d stall cycles", got, errors, stalls);
        $finish;
    end

    initial begin
        #5000000;
        $display("FAILED: uart_tx_fifo testbench timed out");
        $finish;
    end
endmodule
