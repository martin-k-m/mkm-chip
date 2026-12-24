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
//   2. Load-use stall: a load has no value until the end of MEM, so an
//      instruction right behind it that needs the value waits one clock.
//   3. Flush: IF guesses the next pc. EX knows the real one. When they differ,
//      and on traps, MRET and FENCE.I, the two younger instructions, in IF
//      and ID, are thrown away.
//
// The guess comes from a branch target buffer (BTB) of 2**BTB_BITS entries,
// direct mapped, each with a 2-bit saturating counter. PREDICT = 0 removes it:
// the guess is then always pc + 4.
//
// EX is also the point of no return. Every trap is found in EX, so an
// instruction that has reached MEM always completes.
//
// Memory must answer in the same clock (no wait states).
module rv32_core #(
    parameter [31:0] RESET_PC = 32'h8000_0000,
    parameter        PREDICT  = 1,
    parameter        BTB_BITS = 4
) (
    input  wire        clk,
    input  wire        rst,

    output wire [31:0] imem_addr,
    input  wire [31:0] imem_rdata,

    output wire [31:0] dmem_addr,     // byte address; the memory uses bits 31:2
    output wire        dmem_re,
    output wire [3:0]  dmem_wstrb,    // one write enable per byte lane
    output reg  [31:0] dmem_wdata,
    input  wire [31:0] dmem_rdata
`ifdef TRACE
    ,                                 // one record per instruction that leaves WB
    output reg         t_valid,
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
    wire        stall;                // load-use: hold IF and ID, bubble into EX
    wire        redirect;             // EX changes the pc: flush IF and ID
    wire [31:0] redirect_pc;

    // ---- IF ---------------------------------------------------------------
    reg [31:0] pc;
    assign imem_addr = pc;

    // The predictor. It is read here and written in EX, further down.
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
        else if (!stall)   pc <= pred_next;

    // ---- ID ---------------------------------------------------------------
    reg        id_valid;
    reg [31:0] id_pc, id_insn;
    reg        id_pred_taken;         // what IF guessed for this instruction
    reg [31:0] id_pred_next;

    always @(posedge clk)
        if (rst || redirect) id_valid <= 1'b0;
        else if (!stall) begin
            id_valid <= 1'b1;
            id_pc    <= pc;
            id_insn  <= imem_rdata;
            id_pred_taken <= pred_taken;
            id_pred_next  <= pred_next;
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
    reg [31:0] wb_data;

    rv32_regfile regfile (
        .clk(clk),
        .ra1(id_rs1), .rd1(id_rs1_data),
        .ra2(id_rs2), .rd2(id_rs2_data),
        .we(wb_rd_we), .wa(wb_rd), .wd(wb_data)
    );

    // ---- EX ---------------------------------------------------------------
    reg        ex_valid;
    reg [31:0] ex_pc, ex_insn, ex_imm, ex_rs1_data, ex_rs2_data;
    reg [3:0]  ex_alu_op;
    reg        ex_a_pc, ex_a_zero, ex_b_imm, ex_rd_we;
    reg        ex_branch, ex_jal, ex_jalr, ex_load, ex_store, ex_csr;
    reg        ex_ecall, ex_ebreak, ex_mret, ex_fence_i, ex_illegal;
    reg        ex_pred_taken;
    reg [31:0] ex_pred_next;

    wire [4:0] ex_rs1 = ex_insn[19:15];
    wire [4:0] ex_rs2 = ex_insn[24:20];
    wire [4:0] ex_rd  = ex_insn[11:7];
    wire [2:0] ex_f3  = ex_insn[14:12];

    // Load-use hazard: the load is in EX, its first user is in ID.
    wire hazard_rs1 = id_use_rs1 && (id_rs1 == ex_rd);
    wire hazard_rs2 = id_use_rs2 && (id_rs2 == ex_rd);
    assign stall = ex_valid && ex_load && (ex_rd != 5'd0) &&
                   id_valid && (hazard_rs1 || hazard_rs2);

    always @(posedge clk) begin
        ex_valid <= id_valid && !stall && !redirect && !rst;
        ex_pc <= id_pc;            ex_insn <= id_insn;        ex_imm <= id_imm;
        ex_rs1_data <= id_rs1_data; ex_rs2_data <= id_rs2_data;
        ex_alu_op <= id_alu_op;    ex_a_pc <= id_a_pc;        ex_a_zero <= id_a_zero;
        ex_b_imm <= id_b_imm;      ex_rd_we <= id_rd_we;      ex_branch <= id_branch;
        ex_jal <= id_jal;          ex_jalr <= id_jalr;        ex_load <= id_load;
        ex_store <= id_store;      ex_csr <= id_csr;          ex_ecall <= id_ecall;
        ex_ebreak <= id_ebreak;    ex_mret <= id_mret;        ex_fence_i <= id_fence_i;
        ex_illegal <= id_illegal;
        ex_pred_taken <= id_pred_taken;
        ex_pred_next  <= id_pred_next;
    end

    // Forwarding. MEM holds the newer instruction, so MEM wins over WB.
    reg        mem_rd_we;
    reg [4:0]  mem_rd;
    reg [31:0] mem_result;

    wire fwd_mem_rs1 = mem_rd_we && (mem_rd != 5'd0) && (mem_rd == ex_rs1);
    wire fwd_mem_rs2 = mem_rd_we && (mem_rd != 5'd0) && (mem_rd == ex_rs2);
    wire fwd_wb_rs1  = wb_rd_we  && (wb_rd  != 5'd0) && (wb_rd  == ex_rs1);
    wire fwd_wb_rs2  = wb_rd_we  && (wb_rd  != 5'd0) && (wb_rd  == ex_rs2);

    wire [31:0] rs1 = fwd_mem_rs1 ? mem_result : fwd_wb_rs1 ? wb_data : ex_rs1_data;
    wire [31:0] rs2 = fwd_mem_rs2 ? mem_result : fwd_wb_rs2 ? wb_data : ex_rs2_data;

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

    wire [31:0] target_sum = (ex_jalr ? rs1 : ex_pc) + ex_imm;
    wire [31:0] target     = {target_sum[31:1], target_sum[0] && !ex_jalr};

    // CSR access. CSRRS/CSRRC with rs1 = 0 (or immediate 0) must not write.
    wire [31:0] csr_rdata, mtvec, mepc;
    wire        csr_illegal, trap;
    reg  [3:0]  trap_cause;
    reg  [31:0] trap_val;

    rv32_csr csr (
        .clk(clk), .rst(rst),
        .addr(ex_insn[31:20]), .op(ex_f3[1:0]),
        .operand(ex_f3[2] ? {27'd0, ex_rs1} : rs1),
        .access(ex_valid && ex_csr && !ex_illegal),
        .write_req(ex_f3[1:0] == 2'd1 || ex_rs1 != 5'd0),
        .rdata(csr_rdata), .illegal(csr_illegal),
        .trap(trap), .trap_cause(trap_cause), .trap_pc(ex_pc), .trap_val(trap_val),
        .mret(ex_valid && ex_mret), .mtvec(mtvec), .mepc(mepc)
    );

    // Traps. An illegal instruction wins, because its other fields mean nothing.
    wire illegal      = ex_illegal || csr_illegal;
    wire bad_target   = jump && target[1];
    wire bad_data     = (ex_load || ex_store) &&
                        ((ex_f3[1:0] == 2'd1 && alu_y[0]) ||
                         (ex_f3[1:0] == 2'd2 && alu_y[1:0] != 2'd0));
    assign trap = ex_valid && (illegal || bad_target || bad_data || ex_ecall || ex_ebreak);

    always @* begin
        if (illegal)         begin trap_cause = 4'd2;  trap_val = ex_insn; end
        else if (bad_target) begin trap_cause = 4'd0;  trap_val = target;  end
        else if (ex_ebreak)  begin trap_cause = 4'd3;  trap_val = ex_pc;   end
        else if (ex_ecall)   begin trap_cause = 4'd11; trap_val = 32'd0;   end
        else                 begin trap_cause = ex_store ? 4'd6 : 4'd4; trap_val = alu_y; end
    end

    // Was the guess right? Comparing the whole next pc covers every case: wrong
    // direction, wrong target, and a guess made for something that is no jump
    // (possible after a program rewrites its own code).
    wire [31:0] next_pc    = jump ? target : ex_pc + 32'd4;
    wire        mispredict = ex_pred_next != next_pc;

    assign redirect    = ex_valid && (trap || mispredict || ex_mret || ex_fence_i);
    assign redirect_pc = trap ? mtvec : ex_mret ? mepc : ex_fence_i ? ex_pc + 32'd4 : next_pc;

    // Training. Only an instruction that really reached EX writes the predictor,
    // so nothing has to be undone after a flush.
    wire                ex_ctl = ex_branch || ex_jal || ex_jalr;
    wire [BTB_BITS-1:0] ex_idx = ex_pc[BTB_BITS+1:2];
    wire                ex_hit = btb_valid[ex_idx] && btb_tag[ex_idx] == ex_pc[31:BTB_BITS+2];
    wire                train  = PREDICT != 0 && ex_valid && !trap && ex_ctl;
    wire                forget = PREDICT != 0 && ex_valid && ex_pred_taken && !ex_ctl;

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
    reg        mem_load, mem_store;
    reg [2:0]  mem_f3;
    reg [31:0] mem_store_data;

    always @(posedge clk) begin
        mem_rd_we  <= ex_valid && !trap && ex_rd_we && !rst;
        mem_load   <= ex_valid && !trap && ex_load  && !rst;
        mem_store  <= ex_valid && !trap && ex_store && !rst;
        mem_rd     <= ex_rd;
        mem_f3     <= ex_f3;
        mem_result <= (ex_jal || ex_jalr) ? ex_pc + 32'd4 : ex_csr ? csr_rdata : alu_y;
        mem_store_data <= rs2;
    end

    assign dmem_addr  = mem_result;
    assign dmem_re    = mem_load;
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

    // Loads: move the wanted byte to the bottom, then extend the sign or zeros.
    wire [31:0] shifted = dmem_rdata >> {mem_result[1:0], 3'b000};
    reg  [31:0] load_data;
    always @*
        case (mem_f3)
            3'b000:  load_data = {{24{shifted[7]}}, shifted[7:0]};
            3'b001:  load_data = {{16{shifted[15]}}, shifted[15:0]};
            3'b100:  load_data = {24'd0, shifted[7:0]};
            3'b101:  load_data = {16'd0, shifted[15:0]};
            default: load_data = dmem_rdata;
        endcase

    // ---- WB ---------------------------------------------------------------
    always @(posedge clk) begin
        wb_rd_we <= mem_rd_we && !rst;
        wb_rd    <= mem_rd;
        wb_data  <= mem_load ? load_data : mem_result;
    end

`ifdef TRACE
    // Carries the pc and the instruction along, for the testbench only.
    reg        mem_valid, mem_trap;
    reg [31:0] mem_pc, mem_insn;
    always @(posedge clk) begin
        mem_valid <= ex_valid && !rst;  t_valid <= mem_valid && !rst;
        mem_trap  <= trap;              t_trap  <= mem_trap;
        mem_pc    <= ex_pc;             t_pc    <= mem_pc;
        mem_insn  <= ex_insn;           t_insn  <= mem_insn;
        t_load    <= mem_load;          t_wstrb <= dmem_wstrb;
        t_addr    <= dmem_addr;         t_wdata <= dmem_wdata;
    end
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
    reg  [170:0] f_mem;
    reg  [274:0] f_wb;
    reg  [63:0]  f_order;

    // The next pc is what the core really does: the correction, or else the guess.
    wire [170:0] f_ex = {trap, ex_insn, ex_pc, redirect ? redirect_pc : ex_pred_next,
                         ex_use_rs1 ? {ex_rs1, rs1} : 37'd0,
                         ex_use_rs2 ? {ex_rs2, rs2} : 37'd0};
    // A trapped instruction reports no memory access. If it makes one anyway,
    // the memory on the bus and the reported one differ, and bus_dmem fails.
    wire         f_mem_trap = f_mem[170];

    always @(posedge clk) begin
        ex_use_rs1  <= id_use_rs1;
        ex_use_rs2  <= id_use_rs2;
        f_mem_valid <= ex_valid && !rst;
        f_wb_valid  <= f_mem_valid && !rst;
        f_mem       <= f_ex;
        f_wb        <= {f_mem, dmem_addr[31:2], 2'b00,
                        {4{dmem_re && !f_mem_trap}}, f_mem_trap ? 4'd0 : dmem_wstrb,
                        dmem_rdata, dmem_wdata};
        f_order     <= rst ? 64'd0 : f_order + f_wb_valid;
    end

    assign rvfi_valid = f_wb_valid;
    assign rvfi_order = f_order;
    assign {rvfi_trap, rvfi_insn, rvfi_pc_rdata, rvfi_pc_wdata, rvfi_rs1_addr, rvfi_rs1_rdata,
            rvfi_rs2_addr, rvfi_rs2_rdata, rvfi_mem_addr, rvfi_mem_rmask, rvfi_mem_wmask,
            rvfi_mem_rdata, rvfi_mem_wdata} = f_wb;
    assign rvfi_rd_addr  = wb_rd_we ? wb_rd : 5'd0;
    assign rvfi_rd_wdata = rvfi_rd_addr != 5'd0 ? wb_data : 32'd0;
    assign rvfi_halt = 1'b0;          // the core never stops
    assign rvfi_intr = 1'b0;          // no interrupts; a trap's next pc is the handler
    assign rvfi_mode = 2'd3;          // machine mode
    assign rvfi_ixl  = 2'd1;          // 32 bits
`endif
endmodule
