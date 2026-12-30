// Runs one program on the core and writes down every instruction it finishes.
//   +hex=<file>     memory image, one 32-bit word per line, from 0x80000000
//   +tohost=<hex>   address the program stores to when it is done
//   +trace=<file>   optional: one line per finished instruction
//   +max=<n>        give up after n clocks
//   +wait=<n>       optional: in n of 100 clocks a memory port refuses a request,
//                   and in n of 100 cases an answer comes 1 to 4 clocks later
//   +seed=<n>       optional: seed for those waits
//   +zeroregs       optional: all registers start at 0, as on Spike (tools/shrink.py)
//   +reset=<n>      optional: a second reset after n clocks, then the program starts
//                   again from a fresh memory image and the trace says RESET
//   +resetlen=<n>   how many clocks it lasts, default 1
//   +irq=<n>        optional, with IRQ = 1: the interrupt line goes up in clock n and stays up
//   +ack=<hex>      until the program stores to this address. The trace says IRQ and the clock
//   +irqgap=<n>     optional: it goes up again 1 to n clocks after that, again and again
//   +regs           at the end, print all registers and the memory from +from=<hex> to +to=<hex>
//   +keepmem        the memory is not part of that reset: it still answers old reads
// A load, a store or a finished instruction outside the 128 KiB of RAM ends the run
// with OUTSIDE. A fetch from there is no error, because the core fetches ahead of
// jumps. It gets a word that would do harm if it ran: sw x0, 0(x31).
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

    // Each port answers in order from a queue. One entry is enough for a core that
    // keeps to one open read. After a reset without the memory there can be more.
    integer waits = 0, seed = 1, now = 0, b;
    reg     keepmem = 0;
    reg [31:0] iq [0:15], dq [0:15];
    integer    iq_due [0:15], dq_due [0:15], ihead = 0, itail = 0, dhead = 0, dtail = 0;
    function integer delay(input integer unused);
        delay = ($unsigned($random(seed)) % 100 < waits) ? 1 + $unsigned($random(seed)) % 4 : 0;
    endfunction

    always @(posedge clk) begin
        now = now + 1;
        imem_ready  <= !(waits > 0 && $unsigned($random(seed)) % 100 < waits);
        dmem_ready  <= !(waits > 0 && $unsigned($random(seed)) % 100 < waits);
        imem_rvalid <= 0; imem_rdata <= 32'hxxxx_xxxx;
        dmem_rvalid <= 0; dmem_rdata <= 32'hxxxx_xxxx;
        if (rst && !keepmem) begin
            ihead = itail; dhead = dtail;
        end else begin
            if (imem_req && imem_ready) begin
                iq[itail % 16]     = imem_ok ? mem[imem_addr[16:2]] : 32'h000f_a023;
                iq_due[itail % 16] = now + delay(0);
                itail = itail + 1;
            end
            if (ihead != itail && iq_due[ihead % 16] <= now) begin
                imem_rvalid <= 1; imem_rdata <= iq[ihead % 16];
                ihead = ihead + 1;
            end
            if (dmem_req && dmem_ready) begin
                if (fd != 0) $fwrite(fd, "BUS %h %h %h\n", dmem_addr, dmem_wstrb, dmem_wdata);
                if (dmem_ok !== 1'b1) begin
                    $display("OUTSIDE data access at %h, strobes %b", dmem_addr, dmem_wstrb);
                    $finish;
                end else if (dmem_wstrb == 0) begin
                    dq[dtail % 16]     = mem[dword];
                    dq_due[dtail % 16] = now + delay(0);
                    dtail = dtail + 1;
                end else
                    for (b = 0; b < 4; b = b + 1)
                        if (dmem_wstrb[b]) mem[dword][8*b +: 8] <= dmem_wdata[8*b +: 8];
            end
            if (dhead != dtail && dq_due[dhead % 16] <= now) begin
                dmem_rvalid <= 1; dmem_rdata <= dq[dhead % 16];
                dhead = dhead + 1;
            end
        end
    end

    // The device behind the interrupt line.
    reg        irq = 0;
    reg [31:0] ack;
    integer    irq_at, irqgap, irqseed;
    initial begin
        if (!$value$plusargs("irq=%d", irq_at)) irq_at = -1;
        if (!$value$plusargs("ack=%h", ack)) ack = 0;
        if (!$value$plusargs("irqgap=%d", irqgap)) irqgap = 0;
        if (!$value$plusargs("seed=%d", irqseed)) irqseed = 1;
    end
    always @(posedge clk) if (!rst) begin
        if (irq && dmem_req && dmem_ready && dmem_wstrb != 0 && dmem_addr === ack) begin
            irq <= 0;
            if (irqgap > 0) irq_at = cycles + 1 + $unsigned($random(irqseed)) % irqgap;
        end else if (cycles == irq_at) begin
            irq <= 1;
            if (fd != 0) $fwrite(fd, "IRQ %0d\n", cycles);
        end
    end

    parameter LOAD_USE = 1, ALIGN_ADDER = 1, FORWARD = 1, IRQ = 0;
    rv32_core #(.RESET_PC(BASE), .PREDICT(PREDICT), .LOAD_USE(LOAD_USE), .ALIGN_ADDER(ALIGN_ADDER), .FORWARD(FORWARD), .IRQ(IRQ),
                .RAM_BITS(17), .IO_BITS(0)) dut (
        .clk(clk), .rst(rst), .irq(irq),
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
    integer      i, fd, max, cycles, finished, again, resetlen;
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
        if ($test$plusargs("zeroregs")) for (i = 1; i < 32; i = i + 1) dut.regfile.regs[i] = 32'd0;
        cycles = 0; finished = 0;
        repeat (3) @(posedge clk);
        #1 rst = 0;
        if ($value$plusargs("reset=%d", again)) begin
            keepmem = $test$plusargs("keepmem");
            if (!$value$plusargs("resetlen=%d", resetlen)) resetlen = 1;
            repeat (again) @(posedge clk);
            #1 rst = 1;
            repeat (resetlen) @(posedge clk);
            #1 for (i = 0; i < WORDS; i = i + 1) mem[i] = 32'd0;
            $readmemh(hex, mem);
            cycles = 0; finished = 0;
            if (fd != 0) $fwrite(fd, "RESET\n");
            rst = 0;
        end
    end

    reg [31:0] from, to;
    task print_regs;
        begin
            for (i = 1; i < 32; i = i + 1) $display("REG x%0d %h", i, dut.regfile.regs[i]);
            $display("REG mstatus.MIE %b", dut.csr.mie);
            $display("REG mstatus.MPIE %b", dut.csr.mpie);
            $display("REG mie.MEIE %b", dut.csr.meie);
            $display("REG mtvec %h", dut.csr.mtvec);
            $display("REG mscratch %h", dut.csr.mscratch);
            if ($value$plusargs("from=%h", from) && $value$plusargs("to=%h", to))
                for (i = from; i < to; i = i + 4) $display("REG %h %h", i, mem[i[16:2]]);
        end
    endtask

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
        if (t_valid && !t_trap && ((t_pc - BASE) < 4 * WORDS) !== 1'b1) begin
            $display("OUTSIDE instruction at %h", t_pc);
            $finish;
        end
        if (t_valid) begin
            finished <= finished + 1;
            if (fd != 0)
                $fwrite(fd, "%0d %h %h %b %b %0d %h %b %h %h %h\n", cycles, t_pc, t_insn,
                        t_trap, t_rd_we, t_rd, t_rd_data, t_load, t_wstrb, t_addr, t_wdata);
            if (t_wstrb != 0 && t_addr === tohost) begin
                $display("DONE tohost=%h cycles=%0d instructions=%0d", t_wdata, cycles, finished + 1);
                if ($test$plusargs("regs")) print_regs;
                $finish;
            end
        end
        if (cycles == max) begin
            $display("TIMEOUT cycles=%0d instructions=%0d", cycles, finished);
            $finish;
        end
    end
endmodule
