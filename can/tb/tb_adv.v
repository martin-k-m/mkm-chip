// tb_adv: one node. The test decides the bus level clock by clock. It judges nothing;
// tools/adversarial.py writes the commands and checks the log.
//
//   M n                     marker: case n starts
//   L ps level              hold the test's side of the bus at `level` for ps picoseconds
//   R level                 reset
//   Q id ext rtr dlc data   queue a request; it is held until the node takes it
//   F                       forget the queued requests
// Log, with times in ps: M n t, A (time of the start bit of an own frame), T acked, V frame, E code, K level (the
// node's tx pin changed).
`timescale 1ns / 1ps
module tb_adv;
    // The same bit timing for all nodes. Without other values: 1 clock per quantum, sample at 3/4.
    parameter integer N = 16;                        // clocks per bit
    parameter integer BRP = 1, TSEG1 = N * 3 / 4 - 1, TSEG2 = N / BRP - 1 - TSEG1, SJW = N / 8;
    localparam [7:0] CFG_BRP   = BRP - 1;
    localparam [4:0] CFG_TSEG1 = TSEG1 - 1;
    localparam [3:0] CFG_TSEG2 = TSEG2 - 1;
    localparam [1:0] CFG_SJW   = SJW - 1;
    reg quiet_mode = 0;                              // +QUIET: no error flags, see can_bsp

    reg clk = 0, rst = 1, line = 1;
    always #5 clk = ~clk;

    reg         va = 0;
    reg  [28:0] id;
    reg         ext, rtr;
    reg  [3:0]  dlc;
    reg  [63:0] data;
    wire        tx, ready, done, acked, ok, err, rext, rrtr;
    wire [28:0] rid;
    wire [3:0]  rdlc;
    wire [63:0] rdata;
    wire [2:0]  code;
    wire        bus = tx & line;

    can_node a (.cfg_brp(CFG_BRP), .cfg_tseg1(CFG_TSEG1), .cfg_tseg2(CFG_TSEG2), .cfg_sjw(CFG_SJW), .cfg_quiet(quiet_mode), .recover(1'b0), .tec(), .rec(), .passive(), .bus_off(),
        .clk(clk), .rst(rst), .rx(bus), .tx(tx),
        .tx_valid(va), .tx_ready(ready), .tx_id(id), .tx_ext(ext), .tx_rtr(rtr), .tx_dlc(dlc),
        .tx_data(data), .tx_done(done), .tx_acked(acked), .tx_lost(), .tx_err(), .rx_valid(ok), .rx_id(rid),
        .rx_ext(rext), .rx_rtr(rrtr), .rx_dlc(rdlc), .rx_data(rdata), .rx_err(err),
        .rx_err_code(code));

    reg [102:0] queue [0:255];          // id, ext, rtr, dlc, data
    integer     head = 0, tail = 0;

    reg [8*256-1:0] in_name, out_name;
    reg [7:0]       op;
    integer         fin, fout, got, ps, level, n;
    reg             prev_tx = 1, prev_is_tx = 0;
    real            fell = 0;                   // the last time that tx went dominant

    function real now(input dummy);             // ps. $time would be in ns, $rtoi has 32 bits
        now = $realtime * 1000.0;
    endfunction

    // inputs of the node change on the falling edge only
    always @(negedge clk) begin
        if (head != tail) begin
            {id, ext, rtr, dlc, data} = queue[head];
            va = 1;
        end else
            va = 0;
    end

    always @(posedge clk) begin
        if (va && ready && !rst) begin
            head = (head + 1) % 256;
        end
        if (done) $fdisplay(fout, "T %0.0f %b", now(0), acked);
        if (ok)   $fdisplay(fout, "V %0.0f %h %b %b %h %h", now(0), rid, rext, rrtr, rdlc, rdata);
        if (err)  $fdisplay(fout, "E %0.0f %0d", now(0), code);
        if (tx !== prev_tx) $fdisplay(fout, "K %0.0f %b", now(0), tx);
        if (prev_tx && !tx) fell = now(0);
        if (a.is_tx && !prev_is_tx) $fdisplay(fout, "A %0.0f", fell);
        prev_is_tx = a.is_tx;
        prev_tx = tx;
    end

    reg [28:0] q_id;
    reg        q_ext, q_rtr;
    reg [3:0]  q_dlc;
    reg [63:0] q_data;

    initial begin
        if (!$value$plusargs("IN=%s", in_name) || !$value$plusargs("OUT=%s", out_name)) begin
            $display("need +IN +OUT");
            $finish;
        end
        quiet_mode = $test$plusargs("QUIET");
        fin  = $fopen(in_name, "r");
        fout = $fopen(out_name, "w");
        repeat (4) @(negedge clk);
        while ($fscanf(fin, " %c", op) == 1) begin
            case (op)
                "M": begin got = $fscanf(fin, "%d", n); $fdisplay(fout, "M %0d %0.0f", n, now(0)); end
                "L": begin got = $fscanf(fin, "%d %d", ps, level); line = level; #(ps / 1000.0); end
                "R": begin got = $fscanf(fin, "%d", level); rst = level; end
                "F": head = tail;
                "Q": begin
                    got = $fscanf(fin, "%h %h %h %h %h", q_id, q_ext, q_rtr, q_dlc, q_data);
                    queue[tail] = {q_id, q_ext, q_rtr, q_dlc, q_data};
                    tail = (tail + 1) % 256;
                end
                default: begin $fdisplay(fout, "BAD"); $finish; end
            endcase
        end
        $fdisplay(fout, "END");
        $fclose(fout);
        $finish;
    end
endmodule
