// tb_can: plays vectors from a file into can_node and writes down what happens.
// It judges nothing. tools/compare.py makes the vectors and checks the log.
//
//   +MODE=tx    node a sends frames. The log holds every bit on the bus.
//   +MODE=rx    the testbench plays bit strings, each at its own speed. The log holds
//               frames, errors and ACK pulses, with the number of the bit they came in.
//   +MODE=race  node a gets a request to send close to the moment when the testbench starts
//               a frame, or during a frame after which the testbench starts the next one in
//               the third pause bit. The testbench stops when it loses arbitration. Node b listens.
//   +MODE=loop  nodes a and b, on clocks that differ by 0.4 %, send in turns.
`timescale 1ns / 1ps
module tb_can;
    // The same bit timing for all nodes. Without other values: 1 clock per quantum, sample at 3/4.
    parameter integer N = 16;                        // clocks per bit
    parameter integer BRP = 1, TSEG1 = N * 3 / 4 - 1, TSEG2 = N / BRP - 1 - TSEG1, SJW = N / 8;
    localparam [7:0] CFG_BRP   = BRP - 1;
    localparam [4:0] CFG_TSEG1 = TSEG1 - 1;
    localparam [3:0] CFG_TSEG2 = TSEG2 - 1;
    localparam [1:0] CFG_SJW   = SJW - 1;

    reg clka = 0, clkb = 0, rst = 1, rst_b = 1;
    always #5.00 clka = ~clka;
    always #5.02 clkb = ~clkb;

    reg         quiet_mode = 1;                     // no error flags where the testbench plays fixed bits
    reg         line = 1, ext_drive = 1;
    reg         va = 0, vb = 0;
    reg  [28:0] id;
    reg         ext, rtr;
    reg  [3:0]  dlc;
    reg  [63:0] data;
    wire        txa, txb, rda, rdb, lsa, dna, dnb, aka, akb, oka, okb, era, erb;
    wire [28:0] ida, idb;
    wire        exa, exb, rra, rrb;
    wire [3:0]  dla, dlb;
    wire [63:0] daa, dab;
    wire [2:0]  eca, ecb;
    wire        bus = txa & txb & line & ext_drive;

    can_node a (.cfg_brp(CFG_BRP), .cfg_tseg1(CFG_TSEG1), .cfg_tseg2(CFG_TSEG2), .cfg_sjw(CFG_SJW), .cfg_quiet(quiet_mode), .recover(1'b0), .tec(), .rec(), .passive(), .bus_off(),
            .clk(clka), .rst(rst), .rx(bus), .tx(txa),
        .tx_valid(va), .tx_ready(rda), .tx_id(id), .tx_ext(ext), .tx_rtr(rtr), .tx_dlc(dlc),
        .tx_data(data), .tx_done(dna), .tx_acked(aka), .tx_lost(lsa), .tx_err(), .rx_valid(oka), .rx_id(ida), .rx_ext(exa),
        .rx_rtr(rra), .rx_dlc(dla), .rx_data(daa), .rx_err(era), .rx_err_code(eca));
    can_node b (.cfg_brp(CFG_BRP), .cfg_tseg1(CFG_TSEG1), .cfg_tseg2(CFG_TSEG2), .cfg_sjw(CFG_SJW), .cfg_quiet(quiet_mode), .recover(1'b0), .tec(), .rec(), .passive(), .bus_off(),
            .clk(clkb), .rst(rst_b), .rx(bus), .tx(txb),
        .tx_valid(vb), .tx_ready(rdb), .tx_id(id), .tx_ext(ext), .tx_rtr(rtr), .tx_dlc(dlc),
        .tx_data(data), .tx_done(dnb), .tx_acked(akb), .tx_lost(), .tx_err(), .rx_valid(okb), .rx_id(idb), .rx_ext(exb),
        .rx_rtr(rrb), .rx_dlc(dlb), .rx_data(dab), .rx_err(erb), .rx_err_code(ecb));

    reg [8*8-1:0]   mode;
    reg [8*256-1:0] in_name, out_name;
    integer fin, fout, got;

    // ---------------------------------------------------------------- tx
    integer     next_ack, cur_ack = -1, accepted = 0, finished = 0, quiet = 0;
    reg         more = 0, in_frame = 0, prev_tx = 1;
    integer     pos = 0, idx = 0, nbits = 0, crooked = 0, gap = 0, cur_gap = 0;
    reg [255:0] seen = 0;

    task read_frame;
        begin
            got = $fscanf(fin, "%h %h %h %h %h %d", id, ext, rtr, dlc, data, next_ack);
            more = (got == 6);
        end
    endtask

    always @(posedge clka) if (mode == "tx" && !rst) begin
        prev_tx <= txa;
        quiet   <= dna ? 0 : quiet + 1;
        if (dna) begin          // the last bit is over
            $fdisplay(fout, "T %0d %b %0d %0d %0d", nbits, seen, aka, crooked, cur_gap);
            finished = finished + 1;
            in_frame = 0;
            gap      = 0;
            ext_drive <= 1;
        end
        if (!in_frame && !txa) begin
            in_frame = 1;
            cur_gap  = gap;
            pos = 0; idx = 0; nbits = 0; crooked = 0; seen = 0;
        end else if (in_frame) begin
            pos = pos + 1;
            if (pos == N) begin pos = 0; idx = idx + 1; end
        end else begin
            gap = gap + 1;
        end
        if (in_frame) begin
            if (txa != prev_tx && pos != 0) crooked = crooked + 1;   // edge inside a bit
            if (pos == 0) ext_drive <= (idx != cur_ack);
            if (pos == N / 2) begin seen = {seen[254:0], bus}; nbits = nbits + 1; end
        end
        if (quiet > 300 * N) begin $fdisplay(fout, "TIMEOUT"); $finish; end
    end

    // ---------------------------------------------------------------- rx
    integer     vec = -1, bitno = 0, per, gapbits, frac, glitch, stepbit, step, nb, i, low = 0;
    reg [255:0] v;
    // the node sees the line 2 to 3 clocks late, so the bit number is delayed as well
    integer     vec1, vec2, vec3 = -1, bit1, bit2, bit3 = 0, ack_vec, ack_bit;

    always @(posedge clka) if (mode == "rx") begin
        vec1 <= vec;   vec2 <= vec1;  vec3 <= vec2;
        bit1 <= bitno; bit2 <= bit1;  bit3 <= bit2;
        if (oka) $fdisplay(fout, "V %0d %0d %h %b %b %h %h", vec3, bit3, ida, exa, rra, dla, daa);
        if (era) $fdisplay(fout, "E %0d %0d %0d", vec3, bit3, eca);
        if (!rst && !txa) begin
            low = low + 1;
            if (low == N / 2) begin ack_vec = vec3; ack_bit = bit3; end
        end else if (low != 0) begin
            $fdisplay(fout, "A %0d %0d %0d", ack_vec, ack_bit, low);
            low = 0;
        end
    end

    // -------------------------------------------------------------- loop
    integer         waited, arb, nlead, k;
    reg [255:0]     lead;
    reg             beaten;
    always @(posedge clka) if ((mode == "loop" || mode == "race") && !rst) begin
        if (oka) $fdisplay(fout, "R a %h %b %b %h %h", ida, exa, rra, dla, daa);
        if (era) $fdisplay(fout, "E a %0d", eca);
        if (lsa) $fdisplay(fout, "L a");
    end
    always @(posedge clkb) if ((mode == "loop" || mode == "race") && !rst) begin
        if (okb) $fdisplay(fout, "R b %h %b %b %h %h", idb, exb, rrb, dlb, dab);
        if (erb) $fdisplay(fout, "E b %0d", ecb);
    end

    initial begin
        if (!$value$plusargs("MODE=%s", mode) || !$value$plusargs("IN=%s", in_name) ||
            !$value$plusargs("OUT=%s", out_name)) begin
            $display("need +MODE +IN +OUT");
            $finish;
        end
        quiet_mode = (mode == "tx" || mode == "rx");
        fin  = $fopen(in_name, "r");
        fout = $fopen(out_name, "w");
        repeat (4) @(posedge clka);
        #1 rst = 0;

        if (mode == "tx") begin
            read_frame;
            #1 va = more;
            while (more) begin
                @(posedge clka);
                if (rda) begin
                    cur_ack  = next_ack;
                    accepted = accepted + 1;
                    #1 read_frame;
                    va = more;
                end
            end
            while (finished < accepted) @(posedge clka);
        end else if (mode == "rx") begin
            #(14 * N * 10);
            while ($fscanf(fin, "%d %d %d %d %d %d %d %b", per, gapbits, frac, glitch,
                           stepbit, step, nb, v) == 8) begin
                vec = vec + 1;
                for (i = 0; i < nb; i = i + 1) begin
                    bitno = i;
                    line  = v[nb - 1 - i];
                    // one bit can be shorter or longer, so that the next edge comes early or late
                    #((per + (i == stepbit ? step : 0)) / 1000.0);
                end
                line = 1;
                for (i = 0; i < gapbits; i = i + 1) begin
                    bitno = nb + i;
                    if (glitch != 0 && i == gapbits - 1) begin   // a short dominant pulse on an idle bus
                        line = 0; #(glitch * 10.0);
                        line = 1; #(per / 1000.0 - glitch * 10.0);
                    end else
                        #(per / 1000.0);
                end
                #(frac / 1000.0);
            end
            #(20 * N * 10);
        end else if (mode == "race") begin
            @(posedge clkb) #1 rst_b = 0;
            while ($fscanf(fin, "%d %d %h %h %h %h %h %d %d %b %d %b", per, frac, id, ext, rtr, dlc, data,
                           arb, nb, v, nlead, lead) == 12) begin
                #(20 * N * 10 + frac / 1000.0);
                fork
                    begin                                    // the request, `per` ps from now
                        #(per / 1000.0) @(negedge clka) va = 1;
                        waited = 0;
                        @(posedge clka);
                        while (!rda && waited < 400 * N) begin waited = waited + 1; @(posedge clka); end
                        #1 va = 0;
                        while (!dna && waited < 800 * N) begin waited = waited + 1; @(posedge clka); end
                        $fdisplay(fout, "T a %b", aka);
                    end
                    begin                                    // the other frame, one bit from now
                        #(N * 10);
                        for (k = 0; k < nlead; k = k + 1) begin
                            line = lead[nlead - 1 - k];
                            #(N * 10);
                        end
                        line = 1;
                        if (nlead != 0) #(2 * N * 10);
                        beaten = 0;
                        if (txa) begin
                            line = 0;
                            #22;                             // the input flip-flops of node a need 2 clocks
                        end
                        if (!txa) begin
                            line = 1;
                            $fdisplay(fout, "C");
                        end else begin
                            $fdisplay(fout, "P");
                            #(N * 10 - 22);
                            for (i = 1; i < nb && !beaten; i = i + 1) begin
                                line = v[nb - 1 - i];
                                #(N * 5);
                                beaten = (i < arb) && line && !bus;   // a real node would stop as well
                                if (i == nb - 9) $fdisplay(fout, "K %b", !txa);   // node a's own ACK
                                #(N * 5);
                            end
                            line = 1;
                        end
                    end
                join
                $fdisplay(fout, "NEXT");
            end
        end else begin
            @(posedge clkb) #1 rst_b = 0;
            read_frame;
            while (more) begin
                waited = 0;
                if (accepted % 2 == 0) begin
                    #1 va = 1;
                    @(posedge clka); while (!rda && waited < 300 * N) begin waited = waited + 1; @(posedge clka); end
                    #1 va = 0;
                    while (!dna && waited < 600 * N) begin waited = waited + 1; @(posedge clka); end
                    $fdisplay(fout, "T a %b", aka);
                end else begin
                    #1 vb = 1;
                    @(posedge clkb); while (!rdb && waited < 300 * N) begin waited = waited + 1; @(posedge clkb); end
                    #1 vb = 0;
                    while (!dnb && waited < 600 * N) begin waited = waited + 1; @(posedge clkb); end
                    $fdisplay(fout, "T b %b", akb);
                end
                accepted = accepted + 1;
                read_frame;
            end
        end
        $fdisplay(fout, "END");
        $fclose(fout);
        $finish;
    end
endmodule
