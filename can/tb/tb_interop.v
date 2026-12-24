// tb_interop: our node and a CAN controller by somebody else on one bus. Node 1 is `can_top` of freecores/can, the
// OpenCores controller by Igor Mohor, with the registers of an SJA1000. Nodes 0 and 2 are ours. It judges nothing:
// tools/interop.py makes the rounds and compares.
//
// The files of the other core are used as they are. They have a can_btl and a can_bsp too, so interop.py compiles a copy
// of our rtl/ in which these two modules have other names.
//
// The other core is used like a chip: this file writes and reads its registers over its 8 bit bus. It works in PeliCAN mode,
// takes all ids, and one time quantum is 2 clocks, the shortest it can do. Sample point and jump width are those of our nodes.
//
// Input and log are those of tb_err. For node 1 there is no E, X and L line. R comes when the frame was read from
// its receive buffer, T when it says that the transmission was successful.
`timescale 1ns / 1ps
module tb_interop;
    parameter integer N = 32;                        // clocks per bit, a multiple of 16
    parameter integer TSEG1 = N * 3 / 4 - 1, TSEG2 = N - 1 - TSEG1, SJW = N / 8;
    localparam [4:0] CFG_TSEG1 = TSEG1 - 1;
    localparam [3:0] CFG_TSEG2 = TSEG2 - 1;
    localparam [1:0] CFG_SJW   = SJW - 1;
    localparam [7:0] BTR0 = (SJW / 2 - 1) << 6;
    localparam [7:0] BTR1 = (TSEG2 / 2 - 1) << 4 | ((TSEG1 - 1) / 2 - 1);
    localparam integer NODES = 3, MOST = 8192;

    reg  [NODES-1:0] clk = 0, on = 0, out = {NODES{1'b1}}, seen = {NODES{1'b1}}, recover = 0;
    wire [NODES-1:0] tx, busy;
    wire             bus = &out;

    integer per [0:NODES-1], dout [0:NODES-1], din [0:NODES-1], tec0 [0:NODES-1], rec0 [0:NODES-1];
    reg            want [0:NODES-1], ext [0:NODES-1], rtr [0:NODES-1];
    reg [28:0]     id   [0:NODES-1];
    reg [3:0]      dlc  [0:NODES-1];
    reg [63:0]     data [0:NODES-1];
    reg [MOST-1:0] wrong [0:NODES-1], dumb [0:NODES-1];

    reg     go = 0, start = 0;                       // a round begins; the other core is set up and leaves its reset mode
    integer bits = 0, fin, fout, got, n, waited;
    reg [8*256-1:0] in_name, out_name;

    genvar g;
    generate for (g = 0; g < NODES; g = g + 1) begin : node
        reg     flip = 0, block = 0, counting = 0;
        integer at = 0;                              // the number of the bit that is read next

        always #(per[g] / 2000.0) clk[g] = ~clk[g];
        wire pin = tx[g] | block;
        always @(pin) out[g]  <= #(dout[g] / 1000.0) pin;
        always @(bus) seen[g] <= #(din[g] / 1000.0) bus;
        assign busy[g] = on[g] & (at < bits);

        if (g != 1) begin : ours
            wire        ready, done, acked, lost, failed, valid, err;
            wire [28:0] rid;
            wire        rext, rrtr;
            wire [3:0]  rdlc;
            wire [63:0] rdata;
            wire [2:0]  code;
            wire [8:0]  tec;
            wire [7:0]  rec;
            wire        passive, bus_off;
            reg         rst = 1, req = 0, over = 0;

            can_node dut (.cfg_brp(8'd0), .cfg_tseg1(CFG_TSEG1), .cfg_tseg2(CFG_TSEG2), .cfg_sjw(CFG_SJW), .cfg_quiet(1'b0),
                .clk(clk[g]), .rst(rst), .rx(seen[g] ^ flip), .tx(tx[g]),
                .tx_valid(req), .tx_ready(ready), .tx_id(id[g]), .tx_ext(ext[g]), .tx_rtr(rtr[g]),
                .tx_dlc(dlc[g]), .tx_data(data[g]), .tx_done(done), .tx_acked(acked), .tx_lost(lost), .tx_err(failed),
                .rx_valid(valid), .rx_id(rid), .rx_ext(rext), .rx_rtr(rrtr), .rx_dlc(rdlc), .rx_data(rdata),
                .rx_err(err), .rx_err_code(code),
                .recover(recover[g]), .tec(tec), .rec(rec), .passive(passive), .bus_off(bus_off));

            always @(posedge clk[g]) if (!rst) begin
                if (!over) begin
                    if (valid)  $fdisplay(fout, "R %0d %h %b %b %h %h", g, rid, rext, rrtr, rdlc, rdata);
                    if (err)    $fdisplay(fout, "E %0d %0d", g, code);
                    if (lost)   $fdisplay(fout, "L %0d", g);
                    if (failed) $fdisplay(fout, "X %0d %0d", g, code);
                    if (done)   $fdisplay(fout, "T %0d %b", g, acked);
                end
                if (dut.u_btl.sample && !busy[g]) over = 1;
                if (dut.u_btl.sample && busy[g] && (counting || !dut.u_btl.bit_val)) begin
                    counting = 1;
                    $fdisplay(fout, "B %0d %b%b%b %0d %0d %b%b", g, dut.u_btl.bit_val, tx[g], dut.is_tx, tec, rec, passive, bus_off);
                    at = at + 1;
                end
                if (dut.u_btl.q >= N - 3 || dut.u_btl.q <= TSEG1) flip <= counting & wrong[g][at];
                if (dut.u_btl.bit_start) block <= counting & dumb[g][at];
            end

            always @(posedge start) if (on[g]) begin
                @(negedge clk[g]);
                dut.u_fce.tec = tec0[g];
                dut.u_fce.rec = rec0[g];
                rst = 0;
                if (want[g]) begin
                    req = 1;
                    @(negedge clk[g]) req = 0;
                end
            end
            always @(negedge go) begin rst = 1; flip = 0; block = 0; at = 0; counting = 0; over = 0; end
        end else begin : other
            reg        rst = 1, ale = 0, rd = 0, wr = 0, drive = 0;
            reg  [7:0] value = 0, info, a, b, c, d;
            reg [63:0] rdata;
            reg [28:0] rid;
            integer    i;
            wire [7:0] port = drive ? value : 8'hzz;
            wire       irq_n;

            can_top dut (.rst_i(rst), .ale_i(ale), .rd_i(rd), .wr_i(wr), .port_0_io(port), .cs_can_i(1'b1),
                .clk_i(clk[g]), .rx_i(seen[g] ^ flip), .tx_o(tx[g]), .bus_off_on(), .irq_on(irq_n), .clkout_o());

            task write(input [7:0] address, input [7:0] what);
                begin
                    @(negedge clk[g]) begin ale = 1; drive = 1; value = address; end
                    @(negedge clk[g]) begin ale = 0; wr = 1; value = what; end
                    @(negedge clk[g]) begin wr = 0; drive = 0; end
                end
            endtask
            task read(input [7:0] address, output [7:0] what);
                begin
                    @(negedge clk[g]) begin ale = 1; drive = 1; value = address; end
                    @(negedge clk[g]) begin ale = 0; drive = 0; rd = 1; end
                    @(negedge clk[g]) begin what = port; rd = 0; end
                end
            endtask

            // The program of the driver
            always @(posedge go) begin
                if (!on[g]) begin
                    #(N * 100) start = 1;
                end else begin
                    @(negedge clk[g]) rst = 0;
                    repeat (80) @(negedge clk[g]);           // it clears its receive buffer
                    write(31, 8'h88);                        // PeliCAN mode, clock output off
                    write(6, BTR0);
                    write(7, BTR1);
                    for (i = 16; i < 20; i = i + 1) write(i, 8'h00);
                    for (i = 20; i < 24; i = i + 1) write(i, 8'hFF);     // all ids
                    write(4, 8'h01);                         // receive interrupt
                    write(14, rec0[g]);
                    write(15, tec0[g] ? tec0[g] + 1 : 0);   // it takes 1 back when it finds the bus free
                    repeat (4 * N) @(negedge clk[g]);
                    @(posedge dut.i_can_btl.go_sync) start = 1;          // a bit begins: all nodes start together
                    write(0, 8'h00);                         // leave the reset mode
                    if (want[g]) begin
                        if (ext[g]) begin
                            {a, b, c, d} = {id[g], 3'b000};
                            write(17, a); write(18, b); write(19, c); write(20, d);
                        end else begin
                            {a, b} = {id[g][10:0], 5'b00000};
                            write(17, a); write(18, b);
                        end
                        write(16, {ext[g], rtr[g], 2'b00, dlc[g]});
                        for (i = 0; i < 8; i = i + 1) write((ext[g] ? 21 : 19) + i, data[g][8*i +: 8]);
                        write(1, 8'h01);                     // send
                    end
                    while (go) begin
                        @(negedge clk[g]);
                        if (!irq_n) begin
                            rdata = 0;
                            read(16, info);
                            read(17, a); read(18, b); c = 0; d = 0;
                            if (info[7]) begin read(19, c); read(20, d); end
                            rid = info[7] ? {a, b, c, d[7:3]} : {18'd0, a, b[7:5]};
                            if (!info[6])
                                for (i = 0; i < 8 && i < info[3:0]; i = i + 1) read((info[7] ? 21 : 19) + i, rdata[8*i +: 8]);
                            $fdisplay(fout, "R %0d %h %b %b %h %h", g, rid, info[7], info[6], info[3:0], rdata);
                            write(1, 8'h04);                 // release the receive buffer
                            repeat (4) @(negedge clk[g]);
                        end
                        // Bus-off puts it into its reset mode. To come back, the driver ends that and asks again.
                        if (recover[g] && dut.i_can_bsp.node_bus_off && dut.i_can_registers.reset_mode) begin
                            write(0, 8'h00);
                            write(1, 8'h01);
                        end
                    end
                end
            end

            always @(posedge clk[g]) if (start && on[g]) begin
                if (dut.i_can_bsp.tx_successful && counting) $fdisplay(fout, "T %0d 1", g);
                if (dut.sample_point && busy[g] && (counting || !dut.sampled_bit)) begin
                    counting = 1;
                    $fdisplay(fout, "B %0d %b%b%b %0d %0d %b%b", g, dut.sampled_bit, tx[g],
                              dut.i_can_bsp.transmitter & ~dut.i_can_bsp.arbitration_lost,
                              dut.i_can_bsp.tx_err_cnt, dut.i_can_bsp.rx_err_cnt, dut.node_error_passive, dut.node_bus_off);
                    at = at + 1;
                end
                if (dut.i_can_btl.sync | dut.i_can_btl.seg1 | (dut.i_can_btl.quant_cnt == TSEG2 / 2 - 1)) flip <= counting & wrong[g][at];
                if (dut.tx_point) block <= counting & dumb[g][at];
            end
            always @(negedge go) begin rst = 1; flip = 0; block = 0; at = 0; counting = 0; start = 0; end
        end
    end endgenerate

    initial begin
        if (!$value$plusargs("IN=%s", in_name) || !$value$plusargs("OUT=%s", out_name)) begin
            $display("need +IN +OUT");
            $finish;
        end
        if ($test$plusargs("VCD")) begin
            $dumpfile("build/interop.vcd");
            $dumpvars(0, tb_interop);
        end
        fin  = $fopen(in_name, "r");
        fout = $fopen(out_name, "w");
        for (n = 0; n < NODES; n = n + 1) begin per[n] = 10_000; dout[n] = 0; din[n] = 0; end
        #100;
        while ($fscanf(fin, "%d", bits) == 1) begin
            for (n = 0; n < NODES; n = n + 1)
                got = $fscanf(fin, "%b %d %d %d %b %d %d %b %h %b %b %h %h %h %h", on[n], per[n], dout[n], din[n], recover[n],
                              tec0[n], rec0[n], want[n], id[n], ext[n], rtr[n], dlc[n], data[n], wrong[n], dumb[n]);
            #100 go = 1;
            waited = 0;
            #1 while (busy != 0 && waited < bits + 100) begin
                #(N * 10);
                waited = waited + 1;
            end
            if (busy != 0) $fdisplay(fout, "TIMEOUT");
            #(N * 5) go = 0;
            #(N * 20) $fdisplay(fout, "NEXT");
        end
        $fdisplay(fout, "END");
        $fclose(fout);
        $finish;
    end
endmodule
