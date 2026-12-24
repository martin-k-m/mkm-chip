// tb_err: three nodes on one bus, for errors. Each has its own clock and delays, its own
// list of bits that it reads wrong, and a transmitter that can break. It judges nothing:
// tools/errors.py plays the same rounds on a reference in Python and compares every bit.
//
// A round is one line with the number of bits, and one line for each node:
//   on, clock period, delay to the wire, delay from the wire (ps), recover pin, transmit and receive counter at
//   the start, request (0 or 1), id, ext, rtr, dlc, data,
//   the bits read wrong and the bits not sent, as hex numbers: bit 0 of the number is the start bit
// All nodes come out of reset together, and the requests are already there. Each node counts bits by its own
// sample points, from the first dominant bit on, so that a list means the same as in the reference.
//
// Log: B node read tx is_tx tec rec passive bus_off, at each sample, with the state before it. R, E, X, T
// and L as in tb_bus. NEXT after a round.
`timescale 1ns / 1ps
module tb_err;
    parameter integer N = 16;                        // quanta per bit
    parameter integer BRP = 1;                       // clocks per quantum
    localparam [7:0] CFG_BRP   = BRP - 1;
    parameter integer TSEG1 = N * 3 / 4 - 1, TSEG2 = N - 1 - TSEG1, SJW = N / 8;
    localparam [4:0] CFG_TSEG1 = TSEG1 - 1;
    localparam [3:0] CFG_TSEG2 = TSEG2 - 1;
    localparam [1:0] CFG_SJW   = SJW - 1;
    localparam integer NODES = 3, MOST = 8192;

    reg  [NODES-1:0] clk = 0, rst = {NODES{1'b1}}, on = 0, out = {NODES{1'b1}}, seen = {NODES{1'b1}}, recover = 0;
    wire [NODES-1:0] tx, busy;
    wire             bus = &out;

    integer per [0:NODES-1], dout [0:NODES-1], din [0:NODES-1], tec0 [0:NODES-1], rec0 [0:NODES-1];
    reg            want [0:NODES-1], ext [0:NODES-1], rtr [0:NODES-1];
    reg [28:0]     id   [0:NODES-1];
    reg [3:0]      dlc  [0:NODES-1];
    reg [63:0]     data [0:NODES-1];
    reg [MOST-1:0] wrong [0:NODES-1], dumb [0:NODES-1];

    reg     go = 0;
    integer bits = 0, fin, fout, got, n, waited;
    reg [8*256-1:0] in_name, out_name;

    genvar g;
    generate for (g = 0; g < NODES; g = g + 1) begin : node
        wire        ready, done, acked, lost, failed, valid, err;
        wire [28:0] rid;
        wire        rext, rrtr;
        wire [3:0]  rdlc;
        wire [63:0] rdata;
        wire [2:0]  code;
        wire [8:0]  tec;
        wire [7:0]  rec;
        wire        passive, bus_off;
        reg         req = 0, flip = 0, block = 0, counting = 0, over = 0;
        integer     at = 0;                          // the number of the bit that is read next

        always #(per[g] / 2000.0) clk[g] = ~clk[g];
        wire pin = tx[g] | block;
        always @(pin) out[g]  <= #(dout[g] / 1000.0) pin;
        always @(bus) seen[g] <= #(din[g] / 1000.0) bus;
        assign busy[g] = on[g] & (at < bits);

        can_node dut (.cfg_brp(CFG_BRP), .cfg_tseg1(CFG_TSEG1), .cfg_tseg2(CFG_TSEG2), .cfg_sjw(CFG_SJW), .cfg_quiet(1'b0),
            .clk(clk[g]), .rst(rst[g]), .rx(seen[g] ^ flip), .tx(tx[g]),
            .tx_valid(req), .tx_ready(ready), .tx_id(id[g]), .tx_ext(ext[g]), .tx_rtr(rtr[g]),
            .tx_dlc(dlc[g]), .tx_data(data[g]), .tx_done(done), .tx_acked(acked), .tx_lost(lost), .tx_err(failed),
            .rx_valid(valid), .rx_id(rid), .rx_ext(rext), .rx_rtr(rrtr), .rx_dlc(rdlc), .rx_data(rdata),
            .rx_err(err), .rx_err_code(code),
            .recover(recover[g]), .tec(tec), .rec(rec), .passive(passive), .bus_off(bus_off));

        always @(posedge clk[g]) if (!rst[g] && go) begin
            // before the sample is counted: what the last bit led to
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
            // A wrong bit lasts from the start of the bit to its end, as this node sees them. Two flip-flops
            // follow, so it is set 3 clocks before the node looks at the first quantum of the bit.
            if (dut.u_btl.prescaler + (N - dut.u_btl.q) * BRP <= 3 || dut.u_btl.q <= TSEG1) flip <= counting & wrong[g][at];
            if (dut.u_btl.bit_start) block <= counting & dumb[g][at];
        end

        always @(posedge go) begin
            at = 0; counting = 0; over = 0; flip = 0; block = 0;
            if (on[g]) begin
                @(negedge clk[g]);
                dut.u_fce.tec = tec0[g];
                dut.u_fce.rec = rec0[g];
                rst[g] = 0;
                if (want[g]) begin
                    req = 1;
                    @(negedge clk[g]) req = 0;
                end
            end
        end
        always @(negedge go) begin rst[g] = 1; flip = 0; block = 0; end
    end endgenerate

    initial begin
        if (!$value$plusargs("IN=%s", in_name) || !$value$plusargs("OUT=%s", out_name)) begin
            $display("need +IN +OUT");
            $finish;
        end
        if ($test$plusargs("VCD")) begin
            $dumpfile("build/err.vcd");
            $dumpvars(0, tb_err);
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
                #(N * BRP * 10);
                waited = waited + 1;
            end
            if (busy != 0) $fdisplay(fout, "TIMEOUT");
            #(N * BRP * 5) go = 0;                         // tx_done comes at the start of the next bit
            #(N * BRP * 10) $fdisplay(fout, "NEXT");
        end
        $fdisplay(fout, "END");
        $fclose(fout);
        $finish;
    end
endmodule
