// async_fifo: a first-in first-out buffer with a different clock on each side.
//
// Write side (wclk): the word on `wdata` is stored on a clock edge where `winc` is 1
// and `wfull` is 0. Read side (rclk): `rdata` shows the oldest word while `rempty`
// is 0, and that word is removed on a clock edge where `rinc` is 1.
//
// Each side has a pointer that counts its own operations. A pointer is one bit wider
// than the memory address, so "full" and "empty" look different. Each side needs the
// other side's pointer, so both pointers cross between the clocks: as Gray code (one
// bit changes per step) and through two flip-flops.
//
// DEPTH is 2**AW words and AW must be at least 2. Hold both resets together, for a
// few cycles of each clock, before use.
module async_fifo #(
    parameter integer WIDTH = 8,
    parameter integer AW    = 4
) (
    input  wire             wclk,
    input  wire             wrst,     // synchronous to wclk, active high
    input  wire             winc,
    input  wire [WIDTH-1:0] wdata,
    output reg              wfull,

    input  wire             rclk,
    input  wire             rrst,     // synchronous to rclk, active high
    input  wire             rinc,
    output wire [WIDTH-1:0] rdata,
    output reg              rempty
);
    reg [WIDTH-1:0] mem [0:(1 << AW) - 1];

    reg [AW:0] wbin, wgray;           // write pointer, owned by wclk
    reg [AW:0] rbin, rgray;           // read pointer, owned by rclk

    // The only two buses that cross between the clocks. They have names so that the
    // testbench can add wire delay to each bit (tb/tb_async_fifo.v, +SKEW).
    wire [AW:0] wgray_cross = wgray;  // goes to the read side
    wire [AW:0] rgray_cross = rgray;  // goes to the write side

    reg [AW:0] rgray_s1, rgray_s2;    // two flip-flops: read pointer seen from wclk
    reg [AW:0] wgray_s1, wgray_s2;    // two flip-flops: write pointer seen from rclk

    // ---- write side --------------------------------------------------------
    wire        do_write   = winc && !wfull;
    wire [AW:0] wbin_next  = wbin + do_write;
    wire [AW:0] wgray_next = wbin_next ^ (wbin_next >> 1);
    // Full: the write pointer is a whole DEPTH ahead of the read pointer.
    // In Gray code that means: top two bits differ, all other bits are equal.
    wire        full_next  = (wgray_next == {~rgray_s2[AW:AW-1], rgray_s2[AW-2:0]});

    always @(posedge wclk) begin
        if (wrst) begin
            wbin     <= 0;
            wgray    <= 0;
            rgray_s1 <= 0;
            rgray_s2 <= 0;
            wfull    <= 1'b0;
        end else begin
            wbin     <= wbin_next;
            wgray    <= wgray_next;
            rgray_s1 <= rgray_cross;
            rgray_s2 <= rgray_s1;
            wfull    <= full_next;
        end
    end

    always @(posedge wclk)
        if (do_write) mem[wbin[AW-1:0]] <= wdata;

    // ---- read side ---------------------------------------------------------
    wire        do_read    = rinc && !rempty;
    wire [AW:0] rbin_next  = rbin + do_read;
    wire [AW:0] rgray_next = rbin_next ^ (rbin_next >> 1);
    // Empty: the read pointer has caught up with the write pointer.
    wire        empty_next = (rgray_next == wgray_s2);

    always @(posedge rclk) begin
        if (rrst) begin
            rbin     <= 0;
            rgray    <= 0;
            wgray_s1 <= 0;
            wgray_s2 <= 0;
            rempty   <= 1'b1;
        end else begin
            rbin     <= rbin_next;
            rgray    <= rgray_next;
            wgray_s1 <= wgray_cross;
            wgray_s2 <= wgray_s1;
            rempty   <= empty_next;
        end
    end

    assign rdata = mem[rbin[AW-1:0]];
endmodule
