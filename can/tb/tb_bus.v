// tb_bus: three nodes on one bus. Each node has its own clock, its own delay to the wire
// and back, and its own flipped bit on the receive side. Like tb_can it judges nothing:
// tools/bus.py makes the rounds and checks the log.
//
// A round is one line for the bus and one line for each node:
//   bit time in ps, for the flips (the sender's), start gap in ps
//   clock period, delay to the wire, delay from the wire (ps), request (0: none, 1: yes, 2: node is off), when (ps),
//   id, ext, rtr, dlc, data, number of the bit to flip (-1: none),
//   spikes: first one (ps after the first start bit), how many, length (ps), distance (ps)
// The bits are counted from the first start bit on the wire. A round is over when all
// requests are finished and the wire was recessive for 20 bits.
`timescale 1ns / 1ps
module tb_bus;
    // The same bit timing for all nodes. Without other values: 1 clock per quantum, sample at 3/4.
    parameter integer N = 16;                        // clocks per bit
    parameter integer BRP = 1, TSEG1 = N * 3 / 4 - 1, TSEG2 = N / BRP - 1 - TSEG1, SJW = N / 8;
    localparam [7:0] CFG_BRP   = BRP - 1;
    localparam [4:0] CFG_TSEG1 = TSEG1 - 1;
    localparam [3:0] CFG_TSEG2 = TSEG2 - 1;
    localparam [1:0] CFG_SJW   = SJW - 1;
    reg quiet_mode = 0;                              // +QUIET: no error flags, see can_bsp
    localparam integer NODES = 3;

    reg  [NODES-1:0] clk = 0, rst = {NODES{1'b1}}, flip = 0, out = {NODES{1'b1}}, rx = {NODES{1'b1}}, waiting = 0, spiking = 0;
    wire [NODES-1:0] tx;
    wire             bus = &out;

    integer per [0:NODES-1], dout [0:NODES-1], din [0:NODES-1], when_ [0:NODES-1], flipbit [0:NODES-1];
    integer spike [0:NODES-1], spikes [0:NODES-1], spikelen [0:NODES-1], spikegap [0:NODES-1];
    reg  [1:0]  want [0:NODES-1];
    reg         ext [0:NODES-1], rtr [0:NODES-1];
    reg  [28:0] id   [0:NODES-1];
    reg  [3:0]  dlc  [0:NODES-1];
    reg  [63:0] data [0:NODES-1];

    reg     go = 0, first = 0;
    integer tbit = 160_000, gap = 0;
    integer fin, fout, got, n, quiet, waited;
    time    t0;                                      // start of the round
    reg [8*256-1:0] in_name, out_name;

    // the first start bit of the round
    always @(negedge bus) if (!first) begin
        first = 1;
        $fdisplay(fout, "S %0d", $rtoi(($realtime - t0) * 1000.0));
    end

    genvar g;
    generate for (g = 0; g < NODES; g = g + 1) begin : node
        wire        ready, done, acked, lost, failed, valid, err;
        wire [28:0] rid;
        wire        rext, rrtr;
        wire [3:0]  rdlc;
        wire [63:0] rdata;
        wire [2:0]  code;
        reg         req = 0;
        reg [1023:0] heard = 0;                      // what this node read, from its first dominant bit on
        integer      nheard = 0;

        always #(per[g] / 2000.0) clk[g] = ~clk[g];
        always @(tx[g])          out[g] <= #(dout[g] / 1000.0) tx[g];
        always @(bus or flip[g] or spiking[g]) rx[g] <= #(din[g] / 1000.0) bus ^ flip[g] ^ spiking[g];

        can_node dut (.cfg_brp(CFG_BRP), .cfg_tseg1(CFG_TSEG1), .cfg_tseg2(CFG_TSEG2), .cfg_sjw(CFG_SJW), .cfg_quiet(quiet_mode), .recover(1'b0), .tec(), .rec(), .passive(), .bus_off(),
            .clk(clk[g]), .rst(rst[g]), .rx(rx[g]), .tx(tx[g]),
            .tx_valid(req), .tx_ready(ready), .tx_id(id[g]), .tx_ext(ext[g]), .tx_rtr(rtr[g]),
            .tx_dlc(dlc[g]), .tx_data(data[g]), .tx_done(done), .tx_acked(acked), .tx_lost(lost), .tx_err(failed), .rx_valid(valid),
            .rx_id(rid), .rx_ext(rext), .rx_rtr(rrtr), .rx_dlc(rdlc), .rx_data(rdata),
            .rx_err(err), .rx_err_code(code));

        always @(posedge clk[g]) if (!rst[g]) begin
            if (valid) $fdisplay(fout, "R %0d %h %b %b %h %h", g, rid, rext, rrtr, rdlc, rdata);
            if (err)   $fdisplay(fout, "E %0d %0d", g, code);
            if (lost)  $fdisplay(fout, "L %0d", g);
            if (failed) begin
                $fdisplay(fout, "X %0d %0d", g, code);
                waiting[g] = 0;
            end
            if (done) begin
                $fdisplay(fout, "T %0d %b", g, acked);
                waiting[g] = 0;
            end
            if (dut.u_btl.sample && (nheard != 0 || !dut.u_btl.bit_val)) begin
                heard  = {heard[1022:0], dut.u_btl.bit_val};
                nheard = nheard + 1;
            end
        end

        always @(posedge go) if (want[g] == 1) begin
            #(when_[g] / 1000.0) @(negedge clk[g]) req = 1;
            $fdisplay(fout, "Q %0d %0d", g, $rtoi(($realtime - t0) * 1000.0));
            @(posedge clk[g]);
            while (!ready) @(posedge clk[g]);
            #1 req = 0;
        end

        always @(posedge first) if (flipbit[g] >= 0) begin
            #(flipbit[g] * (tbit / 1000.0)) flip[g] = 1;
            #(tbit / 1000.0) flip[g] = 0;
        end

        integer k;
        always @(posedge first) if (spikes[g] > 0) begin
            #(spike[g] / 1000.0);
            for (k = 0; k < spikes[g]; k = k + 1) begin
                spiking[g] = 1; #(spikelen[g] / 1000.0);
                spiking[g] = 0; #((spikegap[g] - spikelen[g]) / 1000.0);
            end
        end

        always @(negedge go) begin
            $fdisplay(fout, "H %0d %0d %b", g, nheard, heard);
            heard  = 0;
            nheard = 0;
        end
    end endgenerate

    // the pins, four times per bit, for the picture of `make demo`
    reg watch = 0;
    always @(posedge first) while (watch && go) begin
        #(tbit / 8000.0) $fdisplay(fout, "W %b %b", tx, bus);
        #(tbit / 8000.0);
    end

    initial begin
        watch = $test$plusargs("WATCH");
        if (!$value$plusargs("IN=%s", in_name) || !$value$plusargs("OUT=%s", out_name)) begin
            $display("need +IN +OUT");
            $finish;
        end
        if ($test$plusargs("VCD")) begin
            $dumpfile("build/bus.vcd");
            $dumpvars(0, tb_bus);
        end
        quiet_mode = $test$plusargs("QUIET");
        fin  = $fopen(in_name, "r");
        fout = $fopen(out_name, "w");
        for (n = 0; n < NODES; n = n + 1) begin per[n] = 10_000; dout[n] = 0; din[n] = 0; flipbit[n] = -1; spikes[n] = 0; end
        #100 rst = 0;
        #(14 * N * 10);
        while ($fscanf(fin, "%d %d", tbit, gap) == 2) begin
            for (n = 0; n < NODES; n = n + 1)
                got = $fscanf(fin, "%d %d %d %d %d %h %b %b %h %h %d %d %d %d %d", per[n], dout[n], din[n], want[n], when_[n],
                              id[n], ext[n], rtr[n], dlc[n], data[n], flipbit[n], spike[n], spikes[n], spikelen[n], spikegap[n]);
            #(gap / 1000.0);
            for (n = 0; n < NODES; n = n + 1) begin
                waiting[n] = (want[n] == 1);
                rst[n]     = (want[n] == 2);
            end
            t0 = $time;
            #0.001 first = 0;
            go = 1;
            quiet  = 0;
            waited = 0;
            while ((waiting != 0 || quiet < 20 * 4) && waited < 4 * 2000) begin
                #(tbit / 4000.0);
                quiet  = bus ? quiet + 1 : 0;
                waited = waited + 1;
            end
            if (waiting != 0) $fdisplay(fout, "TIMEOUT");
            go = 0;
            #1 waiting = 0;
            $fdisplay(fout, "NEXT");
            if (rst != 0) begin                       // a node that comes back must see 11 recessive bits
                rst = 0;
                #(14 * (tbit / 1000.0));
            end
        end
        $fdisplay(fout, "END");
        $fclose(fout);
        $finish;
    end
endmodule
