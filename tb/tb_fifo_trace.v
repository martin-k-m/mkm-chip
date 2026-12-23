// Not a test. A short fixed scenario that prints every signal change, so that
// tools/plot_fifo.py can draw docs/img/async-fifo.svg from a real simulation.
// Three words go in and out first. The write drawn in the figure then takes the
// write pointer from 3 to 4: three binary bits change, one Gray bit changes.
`timescale 1ns/1ps
module tb_fifo_trace;
    reg wclk = 1'b0, rclk = 1'b0;
    always #5 wclk = ~wclk;               // write clock: 10 ns period
    initial begin
        #2;
        forever #7 rclk = ~rclk;          // read clock: 14 ns period
    end

    reg        wrst = 1'b1, rrst = 1'b1, winc = 1'b0, rinc = 1'b0;
    reg  [7:0] wdata = 8'd0;
    wire       wfull, rempty;
    wire [7:0] rdata;

    async_fifo #(.WIDTH(8), .AW(4)) dut (
        .wclk(wclk), .wrst(wrst), .winc(winc), .wdata(wdata), .wfull(wfull),
        .rclk(rclk), .rrst(rrst), .rinc(rinc), .rdata(rdata), .rempty(rempty));

    task write_one;
        begin
            @(negedge wclk) winc = 1'b1; wdata = wdata + 8'd1;
            @(negedge wclk) winc = 1'b0;
        end
    endtask

    initial begin
        repeat (4) @(negedge rclk);
        @(negedge wclk) wrst = 1'b0;
        @(negedge rclk) rrst = 1'b0;

        write_one; write_one; write_one;
        repeat (5) @(negedge rclk);
        rinc = 1'b1;
        repeat (3) @(negedge rclk);
        rinc = 1'b0;
        repeat (5) @(negedge rclk);       // empty again, write pointer at 3

        // ---- the part that is drawn ----
        $display("MARK %0.3f", $realtime);
        write_one;
        wait (!rempty);
        @(negedge rclk) rinc = 1'b1;
        @(negedge rclk) rinc = 1'b0;
        repeat (2) @(negedge rclk);
        $display("END %0.3f", $realtime);
        $finish;
    end

    initial
        $monitor("TRACE %0.3f %b %b %b %b %b %b %b %b %b", $realtime,
                 wclk, winc, dut.wbin, dut.wgray, rclk, dut.wgray_s1, dut.wgray_s2,
                 rempty, rinc);
endmodule
