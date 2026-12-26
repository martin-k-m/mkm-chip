// SystemVerilog testbench for rtl/async_fifo.v. Run with `make sva`.
// Three parts: a driver for each clock, a scoreboard with a queue, and a list of trials.
// The assertions are in fifo_sva.sv.
module tb_fifo_sva;
    import sva_log::*;
    parameter  int AW     = 2;
    localparam int WORDS  = 200;                  // words read in each trial
    localparam int TRIALS = 20;

    // ---- two clocks that have nothing to do with each other ------------------
    int   whalf = 5000, rhalf = 5000;             // half periods in ps
    logic wclk = 0, rclk = 0;
    always #(whalf) wclk = ~wclk;
    always #(rhalf) rclk = ~rclk;

    logic       wrst = 1, rrst = 1, winc, rinc, wfull, rempty;
    logic [7:0] wdata, rdata;
    async_fifo #(.WIDTH(8), .AW(AW)) dut (.*);

    // ---- drivers -------------------------------------------------------------
    // A clocking block fixes when a testbench looks and when it drives: inputs from just
    // before the edge, outputs just after it. So there is no race with the design.
    clocking w @(posedge wclk);
        output winc, wdata;
    endclocking
    clocking r @(posedge rclk);
        output rinc;
    endclocking

    logic sending = 0;
    int   wpct = 100, rpct = 100;                 // how often each side asks, in percent
    // Requests go on while the FIFO is full or empty: it has to refuse them.
    initial forever begin
        @(w);
        w.winc  <= sending && $urandom_range(99) < wpct;
        w.wdata <= 8'($urandom);
    end
    initial forever begin
        @(r);
        r.rinc <= !rrst && $urandom_range(99) < rpct;
    end

    // ---- scoreboard: what goes in must come out, in the same order -----------
    logic [7:0] expected [$];
    logic [7:0] want;
    int         words_read = 0;
    always @(posedge wclk) begin
        if (wrst)                expected.delete();
        else if (winc && !wfull) expected.push_back(wdata);
    end
    always @(posedge rclk) if (!rrst && rinc && !rempty) begin
        words_read = words_read + 1;
        if (expected.size() == 0) fail("read_of_nothing");
        else begin
            want = expected.pop_front();
            assert (rdata == want) else fail("data_order");
        end
    end

    // ---- one trial: reset, run, and sometimes drain --------------------------
    task automatic trial(int wh, int rh, int wp, int rp, bit drain);
        int start;
        whalf = wh; rhalf = rh; wpct = wp; rpct = rp;
        @(negedge wclk);
        wrst = 1; rrst = 1;                       // both together, four edges of each clock
        repeat (4) @(posedge wclk);
        repeat (4) @(posedge rclk);
        @(negedge wclk) wrst = 0;
        @(negedge rclk) rrst = 0;
        start   = words_read;
        sending = 1;
        for (int i = 0; i < 100_000 && words_read < start + WORDS; i++) @(posedge rclk);
        if (words_read < start + WORDS) fail("stuck");
        sending = 0;
        if (drain) begin                          // else the next reset finds words inside
            repeat (2) @(posedge wclk);
            for (int i = 0; i < 5000 && expected.size() != 0; i++) @(posedge rclk);
            if (expected.size() != 0) fail("words_lost");
        end
        repeat (2) @(posedge wclk);               // winc is low before the next reset
    endtask

    initial begin
        for (int t = 0; t < TRIALS && fails.exists("stuck") == 0; t++)
            case (t)
                0:       trial( 1000, 20000, 100, 100, 0);       // fast writer
                1:       trial(20000,  1000, 100, 100, 1);       // fast reader
                2:       trial( 5000,  5001, 100, 100, 0);       // almost the same clock
                default: trial($urandom_range(20000, 1000), $urandom_range(20000, 1000),
                               $urandom_range(100, 10), $urandom_range(100, 10), t[0]);
            endcase
        foreach (hits[name])  $display("COVER %s %0d", name, hits[name]);
        foreach (fails[name]) $display("FAILED %s %0d", name, fails[name]);
        $display("END depth %0d, %0d words read, %0d checks failed",
                 1 << AW, words_read, fails.num());
        $finish;
    end
endmodule
