// Runs one program on the core and writes down every instruction it finishes.
//   +hex=<file>     memory image, one 32-bit word per line, from 0x80000000
//   +tohost=<hex>   address the program stores to when it is done
//   +trace=<file>   optional: one line per finished instruction
//   +max=<n>        give up after n clocks
//   +wait=<n>       optional: in n of 100 clocks a memory port refuses a request,
//                   and in n of 100 cases an answer comes 1 to 4 clocks later
//   +seed=<n>       optional: seed for those waits
// The testbench makes no judgement. The Python tools read what it prints.
`timescale 1ns/1ps
module tb_core;
    parameter         PREDICT = 1;                // 0: no branch predictor
    localparam [31:0] BASE  = 32'h8000_0000;
    localparam        WORDS = 32768;              // 128 KiB

    reg clk = 0, rst = 1;
    always #5 clk = ~clk;

    wire [31:0] imem_addr, dmem_addr, dmem_wdata;
    wire [3:0]  dmem_wstrb;
    wire        imem_req, dmem_req;
    reg         imem_ready = 1, dmem_ready = 1, imem_rvalid = 0, dmem_rvalid = 0;
    reg  [31:0] imem_rdata, dmem_rdata;
    wire        t_valid, t_trap, t_rd_we, t_load;
    wire [31:0] t_pc, t_insn, t_rd_data, t_addr, t_wdata;
    wire [4:0]  t_rd;
    wire [3:0]  t_wstrb;

    // One memory for code and data. Without +wait it behaves like block RAM:
    // always ready, and a read answers in the next clock. The read data is
    // unknown (x) in every clock without rvalid, so nobody can use it by luck.
    reg [31:0] mem [0:WORDS-1];
    wire imem_ok = (imem_addr - BASE) < 4 * WORDS;
    wire dmem_ok = (dmem_addr - BASE) < 4 * WORDS;
    wire [14:0] dword = dmem_addr[16:2];

    integer waits = 0, seed = 1, ileft = 0, dleft = 0, b;   // left: clocks until the answer
    reg [31:0] ilater, dlater;
    function integer delay(input integer unused);
        delay = ($unsigned($random(seed)) % 100 < waits) ? 1 + $unsigned($random(seed)) % 4 : 0;
    endfunction

    always @(posedge clk) begin
        imem_ready  <= !(waits > 0 && $unsigned($random(seed)) % 100 < waits);
        dmem_ready  <= !(waits > 0 && $unsigned($random(seed)) % 100 < waits);
        imem_rvalid <= 0; imem_rdata <= 32'hxxxx_xxxx;
        dmem_rvalid <= 0; dmem_rdata <= 32'hxxxx_xxxx;
        if (ileft > 0) begin
            ileft = ileft - 1;
            if (ileft == 0) begin imem_rvalid <= 1; imem_rdata <= ilater; end
        end
        if (dleft > 0) begin
            dleft = dleft - 1;
            if (dleft == 0) begin dmem_rvalid <= 1; dmem_rdata <= dlater; end
        end
        if (imem_req && imem_ready) begin
            ilater = imem_ok ? mem[imem_addr[16:2]] : 32'd0;
            ileft  = delay(0);
            if (ileft == 0) begin imem_rvalid <= 1; imem_rdata <= ilater; end
        end
        if (dmem_req && dmem_ready) begin
            if (fd != 0) $fwrite(fd, "BUS %h %h %h\n", dmem_addr, dmem_wstrb, dmem_wdata);
            for (b = 0; b < 4; b = b + 1)
                if (dmem_wstrb[b]) mem[dword][8*b +: 8] <= dmem_wdata[8*b +: 8];
            if (dmem_wstrb == 0) begin
                dlater = dmem_ok ? mem[dword] : 32'hxxxx_xxxx;
                dleft  = delay(0);
                if (dleft == 0) begin dmem_rvalid <= 1; dmem_rdata <= dlater; end
            end
        end
    end

    parameter LOAD_USE = 1, ALIGN_ADDER = 1, FORWARD = 1;
    rv32_core #(.RESET_PC(BASE), .PREDICT(PREDICT), .LOAD_USE(LOAD_USE), .ALIGN_ADDER(ALIGN_ADDER), .FORWARD(FORWARD)) dut (
        .clk(clk), .rst(rst),
        .imem_req(imem_req), .imem_addr(imem_addr), .imem_ready(imem_ready),
        .imem_rvalid(imem_rvalid), .imem_rdata(imem_rdata),
        .dmem_req(dmem_req), .dmem_addr(dmem_addr), .dmem_wstrb(dmem_wstrb),
        .dmem_wdata(dmem_wdata), .dmem_ready(dmem_ready),
        .dmem_rvalid(dmem_rvalid), .dmem_rdata(dmem_rdata),
        .t_valid(t_valid), .t_trap(t_trap), .t_pc(t_pc), .t_insn(t_insn),
        .t_rd_we(t_rd_we), .t_rd(t_rd), .t_rd_data(t_rd_data), .t_load(t_load),
        .t_wstrb(t_wstrb), .t_addr(t_addr), .t_wdata(t_wdata)
    );

    coverage cov (.clk(clk), .rst(rst));

    reg [1023:0] hex, trace;
    reg [31:0]   tohost;
    integer      i, fd, max, cycles, finished;
    initial begin
        for (i = 0; i < WORDS; i = i + 1) mem[i] = 32'd0;
        if (!$value$plusargs("hex=%s", hex)) $fatal(1, "+hex is missing");
        if (!$value$plusargs("tohost=%h", tohost)) $fatal(1, "+tohost is missing");
        if (!$value$plusargs("max=%d", max)) max = 200000;
        if (!$value$plusargs("wait=%d", waits)) waits = 0;
        if (!$value$plusargs("seed=%d", seed)) seed = 1;
        fd = 0;
        if ($value$plusargs("trace=%s", trace)) fd = $fopen(trace, "w");
        $readmemh(hex, mem);
        cycles = 0; finished = 0;
        repeat (3) @(posedge clk);
        #1 rst = 0;
    end

    // +pipe prints what is in every stage in every clock, for tools/plot.py.
    reg pipe = 0;
    initial pipe = $test$plusargs("pipe");
    always @(negedge clk) if (pipe && !rst)
        $display("PIPE %h %b%h %b%h %b%h %b%h %b%b %b%b%b%b", dut.pc,
                 dut.id_valid, dut.id_pc, dut.ex_valid, dut.ex_pc, dut.mem_valid, dut.mem_pc,
                 t_valid, t_pc, dut.stall, dut.redirect,
                 cov.ex && cov.m1, cov.ex && cov.m2, cov.ex && cov.w1, cov.ex && cov.w2);

    always @(posedge clk) if (!rst) begin
        cycles <= cycles + 1;
        if (t_valid) begin
            finished <= finished + 1;
            if (fd != 0)
                $fwrite(fd, "%0d %h %h %b %b %0d %h %b %h %h %h\n", cycles, t_pc, t_insn,
                        t_trap, t_rd_we, t_rd, t_rd_data, t_load, t_wstrb, t_addr, t_wdata);
            if (t_wstrb != 0 && t_addr === tohost) begin
                $display("DONE tohost=%h cycles=%0d instructions=%0d", t_wdata, cycles, finished + 1);
                $finish;
            end
        end
        if (cycles == max) begin
            $display("TIMEOUT cycles=%0d instructions=%0d", cycles, finished);
            $finish;
        end
    end
endmodule
