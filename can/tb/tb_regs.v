// tb_regs: the register block can_regs on one bus with a bare can_node. The node is the other side
// on purpose: with a second register block, a wrong byte order in both would not show.
//
// It drives the bus of the processor like fpga/soc_can.v does: one clock per access, the answer
// one clock later. It checks itself, prints BAD for every surprise and DONE with the number of checks.
`timescale 1ns/1ps
module tb_regs;
    localparam ID = 0, D0 = 1, D1 = 2, LEN = 3, STATUS = 4, SETUP = 5, ERRORS = 6;
    localparam FREE = 32'h01, IDLE = 32'h02, FRAME = 32'h04, LOST = 32'h08, PASSIVE = 32'h10, OFF = 32'h20, ON = 32'h40;
    localparam NEXT = 1, CLEAR_LOST = 2, CLEAR_ERROR = 4, RECOVER = 8;
    localparam FIFO_BITS = 2, DEPTH = 1 << FIFO_BITS;
    // 16 clocks per bit: 1 + 11 + 4, SJW 2. Prescaler 2 in one test
    localparam TIMING = {6'd0, 2'd1, 4'd0, 4'd3, 3'd0, 5'd10, 8'd0};
    localparam BIT = 16;

    reg         clk = 0, rst = 0, write = 0, read = 0;
    reg  [2:0]  addr = 0;
    reg  [31:0] wdata = 0;
    wire [31:0] rdata;
    wire        tx, peer_tx;
    reg         cut = 0, peer_on = 0;
    wire        bus = (tx | cut) & (peer_tx | ~peer_on);
    integer     checks = 0;

    can_regs #(.FIFO_BITS(FIFO_BITS)) dut (.clk(clk), .rst(rst), .write(write), .read(read), .addr(addr),
        .wdata(wdata), .rdata(rdata), .can_rx(bus), .can_tx(tx));

    reg         p_valid = 0, p_ext = 0, p_rtr = 0;
    reg  [28:0] p_id = 0;
    reg  [3:0]  p_dlc = 0;
    reg  [63:0] p_data = 0;
    reg  [7:0]  p_brp = 0;
    wire        p_ready, p_got, p_rext, p_rrtr;
    wire [28:0] p_rid;
    wire [3:0]  p_rdlc;
    wire [63:0] p_rdata;
    can_node peer (.clk(clk), .rst(rst | ~peer_on), .cfg_brp(p_brp), .cfg_tseg1(5'd10), .cfg_tseg2(4'd3), .cfg_sjw(2'd1),
        .cfg_quiet(1'b0), .rx(bus), .tx(peer_tx), .tx_valid(p_valid), .tx_ready(p_ready), .tx_id(p_id), .tx_ext(p_ext),
        .tx_rtr(p_rtr), .tx_dlc(p_dlc), .tx_data(p_data), .tx_done(), .tx_acked(), .tx_lost(), .tx_err(),
        .rx_valid(p_got), .rx_id(p_rid), .rx_ext(p_rext), .rx_rtr(p_rrtr), .rx_dlc(p_rdlc), .rx_data(p_rdata),
        .rx_err(), .rx_err_code(), .recover(1'b0), .tec(), .rec(), .passive(), .bus_off());

    // What the peer received, in order.
    reg [98:0] heard [0:255];
    reg [7:0]  heard_n = 0, heard_at = 0;
    always @(posedge clk) if (p_got) begin
        heard[heard_n] <= {p_rext, p_rrtr, p_rid, p_rdlc, p_rdata};
        heard_n <= heard_n + 1;
    end

    always #5 clk = ~clk;

    // ---- the processor's side: signals change just after a clock edge --------
    reg [31:0] got;
    task store(input [2:0] a, input [31:0] v);
        begin write = 1; addr = a; wdata = v; @(posedge clk); #1 write = 0; wdata = 32'hdeadbeef; addr = 7; end
    endtask
    task load(input [2:0] a);
        begin read = 1; addr = a; @(posedge clk); #1 read = 0; addr = 7; got = rdata; end
    endtask
    task clocks(input integer n); begin repeat (n) @(posedge clk); #1; end endtask

    task expect_word(input [2:0] a, input [31:0] want, input [8*32-1:0] what);
        begin
            load(a);
            checks = checks + 1;
            if (got !== want) $display("BAD %0s: word %0d is %h, expected %h, at %0t", what, a, got, want, $time);
        end
    endtask
    task expect_true(input ok, input [8*32-1:0] what);
        begin checks = checks + 1; if (ok !== 1'b1) $display("BAD %0s, at %0t", what, $time); end
    endtask
    task wait_status(input [31:0] mask, input [31:0] want, input integer bits, input [8*32-1:0] what);
        integer n;
        begin
            n = 0; load(STATUS);
            while ((got & mask) !== want && n < bits * 4) begin clocks(BIT / 4); load(STATUS); n = n + 1; end
            expect_true((got & mask) === want, what);
        end
    endtask

    // ---- frames: {ext, rtr, id, dlc, data} -----------------------------------
    function [98:0] random_frame(input integer dummy);
        reg ext, rtr; reg [28:0] id; reg [3:0] dlc; reg [63:0] data; integer i;
        begin
            ext = $urandom; rtr = ($urandom % 5) == 0; dlc = $urandom % 9; data = {$urandom, $urandom};
            id = ext ? $urandom : $urandom & 29'h7ff;
            for (i = 0; i < 8; i = i + 1) if (rtr || i >= dlc) data[8*i +: 8] = 8'd0;   // these do not travel
            random_frame = {ext, rtr, id, dlc, data};
        end
    endfunction
    task dut_send(input [98:0] f);
        begin
            store(ID, {f[98:97], 1'b0, f[96:68]}); store(D0, f[31:0]); store(D1, f[63:32]); store(LEN, f[67:64]);
        end
    endtask
    task peer_send(input [98:0] f);
        begin
            while (!p_ready) clocks(1);
            {p_ext, p_rtr, p_id, p_dlc, p_data} = f; p_valid = 1; clocks(1); p_valid = 0;
        end
    endtask
    task peer_sends_all; begin while (!p_ready) clocks(1); clocks(4 * BIT); end endtask
    task expect_heard(input [98:0] f, input [8*32-1:0] what);
        begin
            checks = checks + 1;
            if (heard_at == heard_n || heard[heard_at] !== f)
                $display("BAD %0s: the peer got %h, expected %h, at %0t", what, heard[heard_at], f, $time);
            heard_at = heard_at + 1;
        end
    endtask
    task expect_frame(input [98:0] f, input [8*32-1:0] what);
        begin
            wait_status(FRAME, FRAME, 400, what);
            expect_word(LEN, f[67:64], what);        // in another order than in the driver
            expect_word(D1, f[63:32], what);
            expect_word(ID, {f[98:97], 1'b0, f[96:68]}, what);
            expect_word(D0, f[31:0], what);
        end
    endtask

    reg [98:0] f [0:15];
    integer    i, k, n;
    initial begin
        // From power-up on, before any clock, the pin must not disturb the bus.
        #1 expect_true(tx, "the pin at power-up");
        rst = 1; clocks(3); expect_true(tx, "the pin in reset"); rst = 0; clocks(1);
        expect_word(STATUS, FREE | IDLE, "after reset");
        expect_word(SETUP, 0, "after reset"); expect_word(ERRORS, 0, "after reset"); expect_word(7, 0, "the empty word");

        // Timing: only while the node is off.
        store(SETUP, 32'h00_00_00_ff);   expect_word(SETUP, 32'h000000ff, "timing, node off");
        store(SETUP, 32'h7fffffff);      expect_word(SETUP, 32'h030f1fff, "only the bits that exist");
        store(SETUP, TIMING | 32'h80000000); expect_word(SETUP, TIMING | 32'h80000000, "timing and enable at once");
        store(SETUP, 32'h83000055);      expect_word(SETUP, TIMING | 32'h80000000, "timing stays while on");
        expect_word(STATUS, FREE | IDLE | ON, "switched on");
        peer_on = 1; clocks(20 * BIT);

        // Random frames, both ways.
        for (i = 0; i < 40; i = i + 1) begin
            f[0] = random_frame(0);
            dut_send(f[0]);
            wait_status(FREE | IDLE, FREE | IDLE, 400, "sent");
            clocks(2 * BIT);
            expect_heard(f[0], "sent frame");
            f[1] = random_frame(0);
            peer_send(f[1]);
            expect_frame(f[1], "received frame");
            expect_word(ID, {f[1][98:97], 1'b0, f[1][96:68]}, "reading twice");
            store(STATUS, NEXT);
            expect_word(STATUS, FREE | IDLE | ON, "frame taken");
        end
        expect_word(ERRORS, 0, "no errors so far");
        store(STATUS, NEXT);                         // nothing there: must do nothing
        expect_word(STATUS, FREE | IDLE | ON, "next on an empty buffer");

        // Two frames wait, a third is refused, the order stays.
        for (i = 0; i < 3; i = i + 1) f[i] = random_frame(0);
        dut_send(f[0]); clocks(2);
        expect_word(STATUS, FREE | ON, "one frame waits");
        dut_send(f[1]); clocks(2);
        expect_word(STATUS, ON, "two frames wait");
        dut_send(f[2]);                              // does nothing
        wait_status(FREE, FREE, 400, "the first one is out");
        expect_word(STATUS, FREE | ON, "the second one is on its way");
        wait_status(IDLE, IDLE, 400, "both are out");
        clocks(300 * BIT);
        expect_heard(f[0], "first of two"); expect_heard(f[1], "second of two");
        expect_true(heard_at == heard_n, "nothing else was sent");

        // Fill the receive buffer several times, so that its pointers go round. One frame too many is lost.
        for (k = 0; k < 6; k = k + 1) begin
            n = k < 4 ? DEPTH + (k & 1) : k - 3;
            for (i = 0; i < n; i = i + 1) begin f[i] = random_frame(0); peer_send(f[i]); end
            peer_sends_all;
            expect_word(STATUS, FREE | IDLE | FRAME | ON | (n > DEPTH ? LOST : 0), "buffer filled");
            for (i = 0; i < n && i < DEPTH; i = i + 1) begin
                expect_frame(f[i], "from the full buffer");
                store(STATUS, NEXT);
            end
            expect_word(STATUS, FREE | IDLE | ON | (n > DEPTH ? LOST : 0), "buffer empty again");
            store(STATUS, CLEAR_LOST);
            expect_word(STATUS, FREE | IDLE | ON, "lost cleared");
        end

        // Take a frame while the next one arrives, at many places in time.
        for (k = 0; k < 24; k = k + 1) begin
            f[0] = random_frame(0); f[1] = random_frame(0); peer_send(f[0]);
            expect_frame(f[0], "first");
            peer_send(f[1]);
            @(posedge dut.rx_valid) #1; clocks(k % 8);
            store(STATUS, NEXT);
            expect_frame(f[1], "taken while one arrives");
            store(STATUS, NEXT);
            expect_word(STATUS, FREE | IDLE | ON, "both taken");
        end

        // Nobody answers. The node goes on and is error passive.
        peer_sends_all; peer_on = 0;
        f[0] = random_frame(0); dut_send(f[0]);
        wait_status(PASSIVE, PASSIVE, 4000, "passive without an ACK");
        expect_word(ERRORS, {5'd0, 3'd5, 8'd0, 7'd0, 9'd128}, "missing ACK");
        store(STATUS, NEXT | CLEAR_LOST | RECOVER);
        expect_word(ERRORS, {5'd0, 3'd5, 8'd0, 7'd0, 9'd128}, "other commands keep the error");
        store(STATUS, CLEAR_ERROR);
        expect_word(ERRORS, {5'd0, 3'd0, 8'd0, 7'd0, 9'd128}, "error cleared, counter stays");

        // The way to the bus is cut: bit errors until bus-off. The frame stays.
        cut = 1;
        wait_status(OFF, OFF, 8000, "bus-off");
        load(ERRORS); expect_true(got[8:0] >= 256, "counter at bus-off"); expect_true(got[26:24] == 1, "a bit error");
        expect_word(STATUS, FREE | PASSIVE | OFF | ON, "bus-off, the frame waits");
        cut = 0; peer_on = 1;
        clocks(1600 * BIT);
        expect_word(STATUS, FREE | PASSIVE | OFF | ON, "no way back without a command");
        store(STATUS, RECOVER);
        clocks(1300 * BIT); load(STATUS); expect_true((got & OFF) != 0, "not back before 1408 bits");
        wait_status(IDLE | OFF | PASSIVE, IDLE, 600, "back, and the frame is out");
        clocks(2 * BIT); expect_heard(f[0], "the frame that waited");
        load(ERRORS); expect_true(got[8:0] == 0, "counter after bus-off");

        // Switching off forgets everything and frees the bus, also in the middle of a frame.
        peer_send(random_frame(0)); peer_sends_all;
        dut_send({2'b00, 29'd0, 4'd8, 64'd0}); dut_send({2'b00, 29'd0, 4'd8, 64'd0});
        @(negedge tx); clocks(BIT / 2);
        store(SETUP, 0); expect_true(tx, "the pin after switching off");
        clocks(1);
        expect_word(STATUS, FREE | IDLE, "all forgotten");
        clocks(40 * BIT);

        // Again, with another timing.
        peer_on = 0; p_brp = 1; clocks(2); peer_on = 1;
        store(SETUP, TIMING | 32'h80000001); clocks(40 * BIT);
        heard_at = heard_n;
        f[0] = random_frame(0); f[1] = random_frame(0);
        dut_send(f[0]); wait_status(IDLE, IDLE, 800, "prescaler 2"); clocks(4 * BIT); expect_heard(f[0], "prescaler 2");
        peer_send(f[1]); expect_frame(f[1], "prescaler 2");
        rst = 1; clocks(1); rst = 0; clocks(1);
        expect_word(STATUS, FREE | IDLE, "reset switches the node off"); expect_word(SETUP, 0, "reset");
        $display("DONE %0d checks", checks);
        $finish;
    end
    initial #10_000_000 begin $display("BAD: no end"); $finish; end
endmodule
