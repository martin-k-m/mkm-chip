// RV32I processor, five pipeline stages, one instruction at a time per stage:
//
//   IF  fetch        ID  decode, read registers     EX  compute, decide jumps
//   MEM load/store   WB  write the register
//
// Names: a signal that starts with id_, ex_, mem_ or wb_ belongs to the
// instruction that is in that stage now.
//
// Three rules keep the pipeline correct:
//   1. Forwarding: EX takes a register value from MEM or WB when an older
//      instruction there has it but has not written it back yet.
//   2. Load-use stall: a load has no value until WB, so an instruction close
//      behind it that needs the value waits in ID.
//   3. Flush: IF guesses the next pc. EX knows the real one. When they differ,
//      and on traps, MRET and FENCE.I, the two younger instructions, in IF
//      and ID, are thrown away.
//
// The guess comes from a branch target buffer (BTB) of 2**BTB_BITS entries,
// direct mapped, each with a 2-bit saturating counter. PREDICT = 0 removes it:
// the guess is then always pc + 4.
//
// EX is also the point of no return. Every trap is found in EX, so an
// instruction that has reached MEM always completes. That is why the core itself
// knows which addresses exist: 2**RAM_BITS bytes of RAM around RESET_PC, and a
// window of 2**IO_BITS bytes for devices, for loads and stores only. An error that
// the memory reported would arrive in WB, too late for a precise trap.
//   - A load or store elsewhere traps in EX. The memory never sees it.
//   - A fetch elsewhere does go out, because IF runs ahead of jumps. The answer is
//     ignored: if the instruction reaches EX, it traps there. So the instruction
//     port must be able to read any address without harm.
//
// The two memory ports (instructions and data) work the same way:
//   - A request is taken at a clock edge where req and ready are both 1.
//   - The answer to a read comes in a later clock, marked by rvalid. Block RAM
//     answers in the next clock. Slower memory just answers later.
//   - Each port has at most one unanswered read. A new request may be taken in
//     the same clock as the answer to the last one, so block RAM keeps up with
//     one instruction per clock.
//   - A write is done when it is taken. It gets no answer. Every request taken
//     in a later clock, on either port, sees it.
//   - A request that was not taken may change or disappear in the next clock.
//   - Reset: the core forgets its open reads. No answer to a read from before the
//     end of a reset may arrive after it. So reset the memory together with the
//     core, or hold the reset until the slowest read is answered. The core cannot
//     check this: such an answer looks like the one it waits for.
// When the data port makes the core wait, `freeze` holds ID, EX, MEM and WB.
//
// With IRQ = 1 there is one interrupt, the machine external one. `irq` is a level in step
// with clk: the device holds it at 1 until the program has dealt with the cause. It
// is taken in EX, like a trap. The instruction in EX has done nothing yet, so it is
// thrown away with the two younger ones, mepc points to it, and it runs after MRET.
// Those in MEM and WB complete. If EX is empty or frozen, the interrupt waits.
module rv32_core #(
    parameter [31:0] RESET_PC = 32'h8000_0000,
    parameter        PREDICT  = 1,
    parameter        BTB_BITS = 4,
    // Clocks lost by an instruction right behind the load it needs.
    // 1: the loaded value goes from memory straight into EX.
    // 2: it goes to the register file first. Shorter wires, more waiting.
    parameter        LOAD_USE = 1,
    // 1: a 2-bit adder of its own finds misaligned loads and stores.
    // 0: the check uses the ALU result. Same behaviour, longer path.
    parameter        ALIGN_ADDER = 1,
    // 0: no forwarding. An instruction waits in ID until every value it reads is
    // in the register file. Only there to measure what forwarding costs and saves.
    parameter        FORWARD = 1,
    // 0: no interrupts. mie and mip read 0 and `irq` is ignored.
    parameter        IRQ = 0,
    parameter        RAM_BITS = 12,           // 4 KiB
    parameter [31:0] IO_BASE  = 32'h1000_0000,
    parameter        IO_BITS  = 4             // 16 bytes. 0: no devices
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        irq,

    output wire        imem_req,
    output wire [31:0] imem_addr,
    input  wire        imem_ready,
    input  wire        imem_rvalid,
    input  wire [31:0] imem_rdata,

    output wire        dmem_req,
    output wire [31:0] dmem_addr,     // byte address; the memory uses bits 31:2
    output wire [3:0]  dmem_wstrb,    // one write enable per byte lane, 0 = read
    output reg  [31:0] dmem_wdata,
    input  wire        dmem_ready,
    input  wire        dmem_rvalid,
    input  wire [31:0] dmem_rdata
`ifdef TRACE
    ,                                 // one record per instruction that leaves WB
    output wire        t_valid,
    output reg         t_trap,
    output reg  [31:0] t_pc,
    output reg  [31:0] t_insn,
    output wire        t_rd_we,
    output wire [4:0]  t_rd,
    output wire [31:0] t_rd_data,
    output reg         t_load,
    output reg  [3:0]  t_wstrb,
    output reg  [31:0] t_addr,
    output reg  [31:0] t_wdata
`endif
`ifdef RISCV_FORMAL
    ,                                 // the same idea in the RVFI format, see formal/
    `RVFI_OUTPUTS
`endif
);
    wire        freeze;               // the data port is not done: hold ID to WB
    wire        stall;                // load-use: hold IF and ID, bubble into EX
    wire        redirect;             // EX changes the pc: flush IF and ID
    wire [31:0] redirect_pc;

    // ---- IF ---------------------------------------------------------------
    // IF sends the address. The memory's answer is the instruction in ID.
    reg [31:0] pc;
    reg        if_busy;               // a fetch was taken and not answered yet
    reg        if_drop;               // it is from before a jump: ignore the answer
    wire       id_stay;

    assign imem_req  = !rst && !id_stay && (!if_busy || imem_rvalid);
    assign imem_addr = pc;
    wire   if_taken  = imem_req && imem_ready;

    // The predictor. It is read here and written in EX, further down. It needs
    // only the pc, so a guess never waits for the memory.
    localparam BTB_N = 1 << BTB_BITS;
    reg [BTB_N-1:0]     btb_valid;
    reg [31:BTB_BITS+2] btb_tag    [0:BTB_N-1];
    reg [31:2]          btb_target [0:BTB_N-1];
    reg [1:0]           btb_ctr    [0:BTB_N-1];   // 0, 1: not taken   2, 3: taken

    wire [BTB_BITS-1:0] if_idx     = pc[BTB_BITS+1:2];
    wire                pred_taken = PREDICT != 0 && btb_valid[if_idx] &&
                                     btb_tag[if_idx] == pc[31:BTB_BITS+2] && btb_ctr[if_idx][1];
    wire [31:0]         pred_next  = pred_taken ? {btb_target[if_idx], 2'b00} : pc + 32'd4;

    always @(posedge clk)
        if (rst)           pc <= RESET_PC;
        else if (redirect) pc <= redirect_pc;
        else if (if_taken) pc <= pred_next;

    always @(posedge clk)
        if (rst) begin
            if_busy <= 1'b0;
            if_drop <= 1'b0;
        end else if (if_taken) begin
            if_busy <= 1'b1;
            if_drop <= redirect;      // taken in the clock of the jump: already wrong
        end else begin
            if (imem_rvalid) if_busy <= 1'b0;
            if (redirect)    if_drop <= 1'b1;
        end

    // ---- ID ---------------------------------------------------------------
    // The answer is there for one clock only. If ID cannot move on in that
    // clock, the instruction is kept in a one-entry buffer.
    reg         kept;
    reg  [31:0] kept_insn, id_pc;
    reg         id_pred_taken;        // what IF guessed for this instruction
    reg  [31:0] id_pred_next;
    wire        id_valid = kept || (if_busy && imem_rvalid && !if_drop);
    wire [31:0] id_insn  = kept ? kept_insn : imem_rdata;
    assign      id_stay  = id_valid && (stall || freeze);

    always @(posedge clk) begin
        if (rst || redirect) kept <= 1'b0;
        else                 kept <= id_stay;
        if (!kept)    kept_insn <= imem_rdata;
        if (if_taken) begin
            id_pc         <= pc;
            id_pred_taken <= pred_taken;
            id_pred_next  <= pred_next;
        end
    end

    wire [4:0]  id_rs1 = id_insn[19:15];
    wire [4:0]  id_rs2 = id_insn[24:20];
    wire [31:0] id_imm, id_rs1_data, id_rs2_data;
    wire [3:0]  id_alu_op;
    wire        id_a_pc, id_a_zero, id_b_imm, id_use_rs1, id_use_rs2, id_rd_we;
    wire        id_branch, id_jal, id_jalr, id_load, id_store, id_csr;
    wire        id_ecall, id_ebreak, id_mret, id_fence_i, id_illegal;

    rv32_decode decode (
        .insn(id_insn), .imm(id_imm), .alu_op(id_alu_op),
        .a_pc(id_a_pc), .a_zero(id_a_zero), .b_imm(id_b_imm),
        .use_rs1(id_use_rs1), .use_rs2(id_use_rs2), .rd_we(id_rd_we),
        .branch(id_branch), .jal(id_jal), .jalr(id_jalr),
        .load(id_load), .store(id_store), .csr(id_csr),
        .ecall(id_ecall), .ebreak(id_ebreak), .mret(id_mret),
        .fence_i(id_fence_i), .illegal(id_illegal)
    );

    reg        wb_rd_we;
    reg [4:0]  wb_rd;
    wire [31:0] wb_data;
    wire        wait_data;            // the load in WB has no answer yet

    rv32_regfile regfile (
        .clk(clk),
        .ra1(id_rs1), .rd1(id_rs1_data),
        .ra2(id_rs2), .rd2(id_rs2_data),
        .we(wb_rd_we && !wait_data), .wa(wb_rd), .wd(wb_data)
    );

    // ---- EX ---------------------------------------------------------------
    reg        ex_valid;
    wire       ex_go = ex_valid && !freeze;   // EX finishes its work in this clock
    reg [31:0] ex_pc, ex_insn, ex_imm, ex_rs1_data, ex_rs2_data;
    reg [3:0]  ex_alu_op;
    reg        ex_a_pc, ex_a_zero, ex_b_imm, ex_rd_we;
    reg        ex_branch, ex_jal, ex_jalr, ex_load, ex_store, ex_csr;
    reg        ex_ecall, ex_ebreak, ex_mret, ex_fence_i, ex_illegal;
    reg        ex_bad_pc;             // it was fetched from where no RAM is
    reg        ex_sum_rs1;            // its address or target starts from rs1, not from the pc
    reg        ex_pred_taken;
    reg [31:0] ex_pred_next;

    wire [4:0] ex_rs1 = ex_insn[19:15];
    wire [4:0] ex_rs2 = ex_insn[24:20];
    wire [4:0] ex_rd  = ex_insn[11:7];
    wire [2:0] ex_f3  = ex_insn[14:12];

    // Load-use hazard: the load is in EX, its first user is in ID.
    reg        mem_rd_we, mem_load, mem_store;
    reg [4:0]  mem_rd;
    wire hazard_rs1 = id_use_rs1 && (id_rs1 == ex_rd);
    wire hazard_rs2 = id_use_rs2 && (id_rs2 == ex_rd);
    wire stall_ex   = ex_valid && ex_load && (ex_rd != 5'd0) &&
                      id_valid && (hazard_rs1 || hazard_rs2);
    // With LOAD_USE = 2 the user also waits while the load is in MEM.
    wire late_rs1   = id_use_rs1 && (id_rs1 == mem_rd);
    wire late_rs2   = id_use_rs2 && (id_rs2 == mem_rd);
    wire stall_mem  = (LOAD_USE == 2) && mem_load && (mem_rd != 5'd0) &&
                      id_valid && (late_rs1 || late_rs2);
    // With FORWARD = 0 it waits for any instruction in EX or MEM that writes the
    // register. The register file passes on what WB writes in this clock.
    wire stall_any  = (FORWARD == 0) && id_valid &&
                      ((ex_valid && ex_rd_we && ex_rd != 5'd0 && |{hazard_rs1, hazard_rs2}) ||
                       (mem_rd_we && mem_rd != 5'd0 && |{late_rs1, late_rs2}));
    assign stall = stall_ex || stall_mem || stall_any;

    always @(posedge clk)
        if (rst)          ex_valid <= 1'b0;
        else if (!freeze) ex_valid <= id_valid && !stall && !redirect;

    always @(posedge clk) if (!freeze) begin
        ex_pc <= id_pc;            ex_insn <= id_insn;        ex_imm <= id_imm;
        ex_rs1_data <= id_rs1_data; ex_rs2_data <= id_rs2_data;
        ex_alu_op <= id_alu_op;    ex_a_pc <= id_a_pc;        ex_a_zero <= id_a_zero;
        ex_b_imm <= id_b_imm;      ex_rd_we <= id_rd_we;      ex_branch <= id_branch;
        ex_jal <= id_jal;          ex_jalr <= id_jalr;        ex_load <= id_load;
        ex_store <= id_store;      ex_csr <= id_csr;          ex_ecall <= id_ecall;
        ex_ebreak <= id_ebreak;    ex_mret <= id_mret;        ex_fence_i <= id_fence_i;
        ex_illegal <= id_illegal;
        ex_bad_pc  <= id_pc[31:RAM_BITS] != RESET_PC[31:RAM_BITS];
        ex_sum_rs1 <= id_jalr || id_load || id_store;
        ex_pred_taken <= id_pred_taken;
        ex_pred_next  <= id_pred_next;
    end

    // Forwarding. MEM holds the newer instruction, so MEM wins over WB.
    reg [31:0] mem_result;
    reg [31:0] wb_result;
    // With LOAD_USE = 2 the instruction in WB is never a load that EX needs.
    wire [31:0] wb_fwd = (LOAD_USE == 2) ? wb_result : wb_data;

    wire fwd_mem_rs1 = mem_rd_we && (mem_rd != 5'd0) && (mem_rd == ex_rs1);
    wire fwd_mem_rs2 = mem_rd_we && (mem_rd != 5'd0) && (mem_rd == ex_rs2);
    wire fwd_wb_rs1  = wb_rd_we  && (wb_rd  != 5'd0) && (wb_rd  == ex_rs1);
    wire fwd_wb_rs2  = wb_rd_we  && (wb_rd  != 5'd0) && (wb_rd  == ex_rs2);

    wire [31:0] rs1 = (FORWARD == 0) ? ex_rs1_data : fwd_mem_rs1 ? mem_result : fwd_wb_rs1 ? wb_fwd : ex_rs1_data;
    wire [31:0] rs2 = (FORWARD == 0) ? ex_rs2_data : fwd_mem_rs2 ? mem_result : fwd_wb_rs2 ? wb_fwd : ex_rs2_data;

    wire [31:0] alu_a = ex_a_pc ? ex_pc : ex_a_zero ? 32'd0 : rs1;
    wire [31:0] alu_b = ex_b_imm ? ex_imm : rs2;
    wire [31:0] alu_y;
    rv32_alu alu (.op(ex_alu_op), .a(alu_a), .b(alu_b), .y(alu_y));

    // Branch decision: f3[2:1] picks the comparison, f3[0] inverts it.
    wire cmp_eq  = (rs1 == rs2);
    wire cmp_lt  = ($signed(rs1) < $signed(rs2));
    wire cmp_ltu = (rs1 < rs2);
    wire cmp     = !ex_f3[2] ? cmp_eq : !ex_f3[1] ? cmp_lt : cmp_ltu;
    wire jump    = ex_jal || ex_jalr || (ex_branch && (cmp ^ ex_f3[0]));

    // One adder for the target of a jump and for the address of a load or store.
    // The ALU has that address too, but later.
    wire [31:0] target_sum = (ex_sum_rs1 ? rs1 : ex_pc) + ex_imm;
    wire [31:0] target     = {target_sum[31:1], target_sum[0] && !ex_jalr};

    // CSR access. CSRRS/CSRRC with rs1 = 0 (or immediate 0) must not write.
    wire [31:0] csr_rdata, mtvec, mepc;
    wire        csr_illegal, trap;
    wire        irq_on;               // an interrupt waits, and mstatus and mie allow it
    reg  [3:0]  trap_cause;
    reg  [31:0] trap_val;

    wire csr_access = ex_go && ex_csr && !ex_illegal && !ex_bad_pc;
    rv32_csr #(.IRQ(IRQ)) csr (
        .clk(clk), .rst(rst), .irq(irq), .irq_on(irq_on),
        .addr(ex_insn[31:20]), .op(ex_f3[1:0]),
        .operand(ex_f3[2] ? {27'd0, ex_rs1} : rs1),
        .access(IRQ != 0 ? csr_access && !irq_on : csr_access),
        .write_req(ex_f3[1:0] == 2'd1 || ex_rs1 != 5'd0),
        .rdata(csr_rdata), .illegal(csr_illegal),
        .trap(trap), .trap_cause(trap_cause), .trap_pc(ex_pc), .trap_val(trap_val),
        .mret(ex_go && ex_mret), .retire(ex_go && !trap), .mtvec(mtvec), .mepc(mepc)
    );

    // Traps. A word from outside the RAM is no instruction at all, so that wins. Then
    // an illegal instruction, because its other fields mean nothing. An address that
    // is misaligned and does not exist counts as misaligned. The spec leaves that open.
    wire illegal      = ex_illegal || csr_illegal;
    wire bad_target   = jump && target[1];
    // For the address only the ALU's adder counts, but its result comes out
    // behind the shifter and the comparisons. Two bits can be added again here.
    wire [1:0] low    = (ALIGN_ADDER != 0) ? rs1[1:0] + ex_imm[1:0] : alu_y[1:0];
    wire bad_data     = (ex_load || ex_store) &&
                        ((ex_f3[1:0] == 2'd1 && low[0]) ||
                         (ex_f3[1:0] == 2'd2 && low != 2'd0));
    wire in_ram       = target_sum[31:RAM_BITS] == RESET_PC[31:RAM_BITS];
    wire in_io        = IO_BITS != 0 && target_sum[31:IO_BITS] == IO_BASE[31:IO_BITS];
    wire bad_access   = (ex_load || ex_store) && !in_ram && !in_io;
    wire exception    = illegal || bad_target || bad_data || bad_access || ex_bad_pc || ex_ecall || ex_ebreak;
    // An interrupt is a trap that beats all of these. The instruction in EX gets its turn, and
    // its own trap, after the handler. rv32_csr.v puts in the cause.
    assign trap = IRQ != 0 ? ex_go && (irq_on || exception) : ex_go && exception;

    always @* begin
        if (ex_bad_pc)       begin trap_cause = 4'd1;  trap_val = ex_pc;   end
        else if (illegal)    begin trap_cause = 4'd2;  trap_val = ex_insn; end
        else if (bad_target) begin trap_cause = 4'd0;  trap_val = target;  end
        else if (ex_ebreak)  begin trap_cause = 4'd3;  trap_val = ex_pc;   end
        else if (ex_ecall)   begin trap_cause = 4'd11; trap_val = 32'd0;   end
        else if (bad_data)   begin trap_cause = ex_store ? 4'd6 : 4'd4; trap_val = alu_y; end
        else                 begin trap_cause = ex_store ? 4'd7 : 4'd5; trap_val = alu_y; end
    end

    // Was the guess right? Comparing the whole next pc covers every case: wrong
    // direction, wrong target, and a guess made for something that is no jump
    // (possible after a program rewrites its own code).
    wire [31:0] next_pc    = jump ? target : ex_pc + 32'd4;
    wire        mispredict = ex_pred_next != next_pc;

    assign redirect    = ex_go && (trap || mispredict || ex_mret || ex_fence_i);
    assign redirect_pc = trap ? mtvec : ex_mret ? mepc : ex_fence_i ? ex_pc + 32'd4 : next_pc;

    // Training. Only an instruction that really reached EX writes the predictor,
    // so nothing has to be undone after a flush.
    wire                ex_ctl = ex_branch || ex_jal || ex_jalr;
    wire [BTB_BITS-1:0] ex_idx = ex_pc[BTB_BITS+1:2];
    wire                ex_hit = btb_valid[ex_idx] && btb_tag[ex_idx] == ex_pc[31:BTB_BITS+2];
    wire                train  = PREDICT != 0 && ex_go && !trap && ex_ctl;
    wire                forget = PREDICT != 0 && ex_go && ex_pred_taken && !ex_ctl;

    always @(posedge clk)
        if (rst) btb_valid <= {BTB_N{1'b0}};
        else if (train && ex_hit) begin
            if (jump) begin
                btb_target[ex_idx] <= target[31:2];
                if (btb_ctr[ex_idx] != 2'd3) btb_ctr[ex_idx] <= btb_ctr[ex_idx] + 2'd1;
            end else begin
                if (btb_ctr[ex_idx] != 2'd0) btb_ctr[ex_idx] <= btb_ctr[ex_idx] - 2'd1;
            end
        end else if (train && jump) begin         // a new entry starts "weakly taken"
            btb_valid[ex_idx]  <= 1'b1;
            btb_tag[ex_idx]    <= ex_pc[31:BTB_BITS+2];
            btb_target[ex_idx] <= target[31:2];
            btb_ctr[ex_idx]    <= 2'd2;
        end else if (forget) btb_valid[ex_idx] <= 1'b0;

    // ---- MEM --------------------------------------------------------------
    // MEM sends the data address. The memory's answer arrives in WB.
    reg [2:0]  mem_f3;
    reg [31:0] mem_store_data;

    always @(posedge clk)
        if (rst) {mem_rd_we, mem_load, mem_store} <= 3'b000;
        else if (!freeze) begin
            mem_rd_we  <= ex_valid && !trap && ex_rd_we;
            mem_load   <= ex_valid && !trap && ex_load;
            mem_store  <= ex_valid && !trap && ex_store;
        end

    always @(posedge clk) if (!freeze) begin
        mem_rd     <= ex_rd;
        mem_f3     <= ex_f3;
        mem_result <= (ex_jal || ex_jalr) ? ex_pc + 32'd4 : ex_csr ? csr_rdata : alu_y;
        mem_store_data <= rs2;
    end

    // While the load in WB waits, MEM stays quiet: its instruction cannot move
    // to WB, so a request now would be made twice.
    wire   mem_access = mem_load || mem_store;
    assign dmem_req   = mem_access && !wait_data;
    assign freeze     = wait_data || (mem_access && !dmem_ready);

    assign dmem_addr  = mem_result;
    assign dmem_wstrb = !mem_store        ? 4'b0000
                      : mem_f3[1:0] == 2'd0 ? 4'b0001 << mem_result[1:0]
                      : mem_f3[1:0] == 2'd1 ? 4'b0011 << mem_result[1:0]
                      :                     4'b1111;

    // A byte or halfword store repeats the value; the strobes pick the lane.
    always @*
        case (mem_f3[1:0])
            2'd0:    dmem_wdata = {4{mem_store_data[7:0]}};
            2'd1:    dmem_wdata = {2{mem_store_data[15:0]}};
            default: dmem_wdata = mem_store_data;
        endcase

    // ---- WB ---------------------------------------------------------------
    reg        wb_load;               // the value still has to come from the memory
    reg [2:0]  wb_f3;
    assign wait_data = wb_load && !dmem_rvalid;

    // Loads: move the wanted byte to the bottom, then extend the sign or zeros.
    wire [31:0] shifted = dmem_rdata >> {wb_result[1:0], 3'b000};
    reg  [31:0] load_data;
    always @*
        case (wb_f3)
            3'b000:  load_data = {{24{shifted[7]}}, shifted[7:0]};
            3'b001:  load_data = {{16{shifted[15]}}, shifted[15:0]};
            3'b100:  load_data = {24'd0, shifted[7:0]};
            3'b101:  load_data = {16'd0, shifted[15:0]};
            default: load_data = dmem_rdata;
        endcase
    assign wb_data = wb_load ? load_data : wb_result;

    always @(posedge clk)
        if (rst) {wb_rd_we, wb_load} <= 2'b00;
        else if (!freeze) begin
            wb_rd_we  <= mem_rd_we;
            wb_load   <= mem_load;
            wb_rd     <= mem_rd;
            wb_f3     <= mem_f3;
            wb_result <= mem_result;
        end else if (!wait_data) begin
            // The answer came, but MEM still waits, so WB stays. Keep the value:
            // the memory shows it for one clock only and EX may need it.
            wb_load   <= 1'b0;
            wb_result <= wb_data;
        end

`ifdef TRACE
    // Carries the pc and the instruction along, for the testbench only.
    reg        mem_valid, mem_trap, wb_valid;
    reg [31:0] mem_pc, mem_insn;
    always @(posedge clk)
        if (rst) {mem_valid, wb_valid} <= 2'b00;
        else if (!freeze) begin
            mem_valid <= ex_valid && !irq_on;   wb_valid <= mem_valid;
            mem_trap  <= trap;              t_trap  <= mem_trap;
            mem_pc    <= ex_pc;             t_pc    <= mem_pc;
            mem_insn  <= ex_insn;           t_insn  <= mem_insn;
            t_load    <= mem_load;          t_wstrb <= dmem_wstrb;
            t_addr    <= dmem_addr;         t_wdata <= dmem_wdata;
        end
    assign t_valid   = wb_valid && !freeze;
    assign t_rd_we   = wb_rd_we && (wb_rd != 5'd0);
    assign t_rd      = wb_rd;
    assign t_rd_data = wb_data;
`endif

`ifdef RISCV_FORMAL
    // The RISC-V Formal Interface: one record per instruction that leaves WB.
    // Only the formal check compiles this (formal/). It reads the pipeline and
    // drives nothing in it.
    reg          ex_use_rs1, ex_use_rs2;
    reg          f_mem_valid, f_wb_valid;
    reg          f_entered;           // the next instruction in EX is the first of an interrupt handler
    reg  [171:0] f_mem;
    reg  [243:0] f_wb;
    reg  [31:0]  f_rdata;             // the last answer of the data memory
    reg  [63:0]  f_order;

    // The next pc is what the core really does: the correction, or else the guess.
    wire [171:0] f_ex = {f_entered, trap, ex_insn, ex_pc, redirect ? redirect_pc : ex_pred_next,
                         ex_use_rs1 ? {ex_rs1, rs1} : 37'd0,
                         ex_use_rs2 ? {ex_rs2, rs2} : 37'd0};

    always @(posedge clk) begin
        if (rst) {f_mem_valid, f_wb_valid} <= 2'b00;
        else if (!freeze) begin
            f_mem_valid <= ex_valid && !irq_on;   // an instruction that gave way is not reported
            f_wb_valid  <= f_mem_valid;
        end
        if (!freeze) begin
            ex_use_rs1 <= id_use_rs1;
            ex_use_rs2 <= id_use_rs2;
            f_mem      <= f_ex;
            f_wb       <= {f_mem, dmem_addr[31:2], 2'b00, {4{mem_load}}, dmem_wstrb, dmem_wdata};
        end
        if (rst)        f_entered <= 1'b0;
        else if (ex_go) f_entered <= irq_on;
        if (dmem_rvalid) f_rdata <= dmem_rdata;
        f_order <= rst ? 64'd0 : f_order + rvfi_valid;
    end

    assign rvfi_valid = f_wb_valid && !freeze;
    assign rvfi_order = f_order;
    assign {rvfi_intr, rvfi_trap, rvfi_insn, rvfi_pc_rdata, rvfi_pc_wdata, rvfi_rs1_addr, rvfi_rs1_rdata,
            rvfi_rs2_addr, rvfi_rs2_rdata, rvfi_mem_addr, rvfi_mem_rmask, rvfi_mem_wmask,
            rvfi_mem_wdata} = f_wb;
    assign rvfi_mem_rdata = dmem_rvalid ? dmem_rdata : f_rdata;
    assign rvfi_rd_addr  = wb_rd_we ? wb_rd : 5'd0;
    assign rvfi_rd_wdata = rvfi_rd_addr != 5'd0 ? wb_data : 32'd0;
    assign rvfi_halt = 1'b0;          // the core never stops
    assign rvfi_mode = 2'd3;          // machine mode
    assign rvfi_ixl  = 2'd1;          // 32 bits
`ifdef RISCV_FORMAL_CSR_MIP
    // Not from the pipeline: just the input `irq` of two clocks ago. With block RAM timing the
    // instruction that is reported now was in EX then.
    reg [1:0] f_irq;
    always @(posedge clk) f_irq <= {f_irq[0], irq};
    assign rvfi_csr_mip_rdata = {20'd0, f_irq[1], 11'd0};
    assign {rvfi_csr_mip_rmask, rvfi_csr_mip_wmask, rvfi_csr_mip_wdata} = 96'd0;
`endif

`ifdef TRAP_COVER
    // Can the solver reach the two hard moments for a trap? Part of the cover check.
    reg f_held;                       // the instruction in EX had to wait for the memory
    always @(posedge clk) begin
        f_held <= !rst && ex_valid && freeze;
        if (!rst) begin
            trap_during_load_use_stall: cover (trap && stall_ex);
`ifdef IRQ
            irq_instead_of_store:       cover (ex_go && irq_on && ex_store);
            irq_during_load_use_stall:  cover (ex_go && irq_on && stall_ex);
`ifndef BLOCK_RAM_TIMING
            irq_after_memory_wait:      cover (ex_go && irq_on && f_held);
`endif
`endif
`ifndef BLOCK_RAM_TIMING
            trap_after_memory_wait:     cover (trap && f_held);
`endif
        end
    end
`endif
`endif
endmodule
