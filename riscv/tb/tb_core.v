// Runs one program on the core and writes down every instruction it finishes.
//   +hex=<file>     memory image, one 32-bit word per line, from 0x80000000
//   +tohost=<hex>   address the program stores to when it is done
//   +trace=<file>   optional: one line per finished instruction
//   +max=<n>        give up after n clocks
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
    wire        dmem_re;
    wire        t_valid, t_trap, t_rd_we, t_load;
    wire [31:0] t_pc, t_insn, t_rd_data, t_addr, t_wdata;
    wire [4:0]  t_rd;
    wire [3:0]  t_wstrb;

    // One memory for code and data. Reads answer in the same clock.
    reg [31:0] mem [0:WORDS-1];
    wire imem_ok = (imem_addr - BASE) < 4 * WORDS;
    wire dmem_ok = (dmem_addr - BASE) < 4 * WORDS;
    wire [14:0] dword = dmem_addr[16:2];
    wire [31:0] imem_rdata = imem_ok ? mem[imem_addr[16:2]] : 32'd0;
    wire [31:0] dmem_rdata = dmem_ok ? mem[dword] : 32'hxxxx_xxxx;

    integer b;
    always @(posedge clk)
        for (b = 0; b < 4; b = b + 1)
            if (dmem_wstrb[b]) mem[dword][8*b +: 8] <= dmem_wdata[8*b +: 8];

    rv32_core #(.RESET_PC(BASE), .PREDICT(PREDICT)) dut (
        .clk(clk), .rst(rst),
        .imem_addr(imem_addr), .imem_rdata(imem_rdata),
        .dmem_addr(dmem_addr), .dmem_re(dmem_re), .dmem_wstrb(dmem_wstrb),
        .dmem_wdata(dmem_wdata), .dmem_rdata(dmem_rdata),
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
