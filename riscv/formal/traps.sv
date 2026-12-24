// Traps and CSRs, checked against a second description of them. This module sees
// only the RVFI records: which instruction finished, with what register values and
// what effect. From them it keeps its own copy of the CSRs, as the privileged
// specification says they change, and compares. It never looks inside the core.
// tools/formal.py runs it as a riscv-formal check, one `define per rule below.
//
// Where the specification leaves a choice, this is the choice of the core, and of
// Spike: mtval is the instruction word, the bad address, the pc of an EBREAK, or 0
// for an ECALL.
//
// TRAP_WHEN compares the decision to trap in the checked clock. The other rules take
// the core's own decision for the clocks before, which TRAP_WHEN checked there. That
// spares the solver a second adder and comparison for every clock of the history.
// So the rules belong together: one of them alone says less. After reset every CSR is 0, except MPP, which always reads 3.
module rvfi_traps_check (
    input clock, reset, check,
    `RVFI_INPUTS
);
    wire [31:0] insn = rvfi_insn;
    wire [31:0] pc   = rvfi_pc_rdata;
    wire [31:0] rs1  = rvfi_rs1_rdata;
    wire [31:0] rs2  = rvfi_rs2_rdata;
    wire [6:0]  op   = insn[6:0];
    wire [2:0]  f3   = insn[14:12];

    // ---- which instruction words exist, line by line from the instruction listing
    reg exists;
    always @* begin
        exists = 1'b0;
        casez (insn)
            32'b???????_?????_?????_???_?????_0110111,     // LUI
            32'b???????_?????_?????_???_?????_0010111,     // AUIPC
            32'b???????_?????_?????_???_?????_1101111,     // JAL
            32'b???????_?????_?????_000_?????_1100111,     // JALR
            32'b???????_?????_?????_000_?????_1100011,     // BEQ
            32'b???????_?????_?????_001_?????_1100011,     // BNE
            32'b???????_?????_?????_100_?????_1100011,     // BLT
            32'b???????_?????_?????_101_?????_1100011,     // BGE
            32'b???????_?????_?????_110_?????_1100011,     // BLTU
            32'b???????_?????_?????_111_?????_1100011,     // BGEU
            32'b???????_?????_?????_000_?????_0000011,     // LB
            32'b???????_?????_?????_001_?????_0000011,     // LH
            32'b???????_?????_?????_010_?????_0000011,     // LW
            32'b???????_?????_?????_100_?????_0000011,     // LBU
            32'b???????_?????_?????_101_?????_0000011,     // LHU
            32'b???????_?????_?????_000_?????_0100011,     // SB
            32'b???????_?????_?????_001_?????_0100011,     // SH
            32'b???????_?????_?????_010_?????_0100011,     // SW
            32'b???????_?????_?????_000_?????_0010011,     // ADDI
            32'b???????_?????_?????_010_?????_0010011,     // SLTI
            32'b???????_?????_?????_011_?????_0010011,     // SLTIU
            32'b???????_?????_?????_100_?????_0010011,     // XORI
            32'b???????_?????_?????_110_?????_0010011,     // ORI
            32'b???????_?????_?????_111_?????_0010011,     // ANDI
            32'b0000000_?????_?????_001_?????_0010011,     // SLLI
            32'b0000000_?????_?????_101_?????_0010011,     // SRLI
            32'b0100000_?????_?????_101_?????_0010011,     // SRAI
            32'b0000000_?????_?????_???_?????_0110011,     // ADD SLL SLT SLTU XOR SRL OR AND
            32'b0100000_?????_?????_000_?????_0110011,     // SUB
            32'b0100000_?????_?????_101_?????_0110011,     // SRA
            32'b???????_?????_?????_000_?????_0001111,     // FENCE
            32'b???????_?????_?????_001_?????_0001111,     // FENCE.I
            32'h00000073, 32'h00100073,                    // ECALL, EBREAK
            32'h30200073, 32'h10500073:                    // MRET, WFI
                exists = 1'b1;
            32'b???????_?????_?????_?01_?????_1110011,     // CSRRW, CSRRWI
            32'b???????_?????_?????_?1?_?????_1110011:     // CSRRS, CSRRC, CSRRSI, CSRRCI
                exists = csr_exists && !(csr_writes && insn[31:30] == 2'b11);
            default: ;
        endcase
    end

    // ---- the CSRs
    reg        mie, mpie;
    reg [31:0] mtvec, mscratch, mepc, mcause, mtval;

    wire        is_csr     = op == 7'b1110011 && f3[1:0] != 2'b00;
    wire        csr_writes = f3[1:0] == 2'b01 || insn[19:15] != 5'd0;
    wire [31:0] csr_arg    = f3[2] ? {27'd0, insn[19:15]} : rs1;
    reg         csr_exists;
    reg  [31:0] csr_old;
    always @* begin
        csr_exists = 1'b1;
        csr_old    = 32'd0;
        case (insn[31:20])
            12'h300: csr_old = 32'h1800 | (mpie << 7) | (mie << 3);
            12'h301: csr_old = (32'd1 << 30) | (32'd1 << ("I" - "A"));
            12'h305: csr_old = mtvec;
            12'h340: csr_old = mscratch;
            12'h341: csr_old = mepc;
            12'h342: csr_old = mcause;
            12'h343: csr_old = mtval;
            12'h304, 12'h344: ;                            // mie, mip: no interrupts
            12'hF11, 12'hF12, 12'hF13, 12'hF14, 12'hF15: ; // read-only, all 0
            default: csr_exists = 1'b0;
        endcase
    end
    wire [31:0] csr_new = f3[1:0] == 2'b01 ? csr_arg
                        : f3[1:0] == 2'b10 ? csr_old | csr_arg : csr_old & ~csr_arg;

    // ---- does it trap, and why
    wire signed [31:0] imm_i = $signed(insn) >>> 20;
    wire [31:0] imm_s = {imm_i[31:5], insn[11:7]};
    wire [31:0] imm_b = {{20{insn[31]}}, insn[7], insn[30:25], insn[11:8], 1'b0};
    wire [31:0] imm_j = {{12{insn[31]}}, insn[19:12], insn[20], insn[30:21], 1'b0};
    wire is_load   = op == 7'b0000011;
    wire is_store  = op == 7'b0100011;
    wire is_mret   = insn == 32'h30200073;
    wire [31:0] address = rs1 + (is_store ? imm_s : imm_i);
    wire bad_address = (is_load || is_store) &&
                       ((f3[1:0] == 2'b01 && address[0]) || (f3[1:0] == 2'b10 && address[1:0] != 2'b00));

    reg        jumps;
    reg [31:0] target;
    always @* begin
        jumps  = 1'b0;
        target = pc + imm_b;
        case (op)
            7'b1101111: begin jumps = 1'b1; target = pc + imm_j; end
            7'b1100111: begin jumps = 1'b1; target = (rs1 + imm_i) & ~32'd1; end
            7'b1100011:
                case (f3)
                    3'b000:  jumps = rs1 == rs2;
                    3'b001:  jumps = rs1 != rs2;
                    3'b100:  jumps = $signed(rs1) < $signed(rs2);
                    3'b101:  jumps = $signed(rs1) >= $signed(rs2);
                    3'b110:  jumps = rs1 < rs2;
                    3'b111:  jumps = rs1 >= rs2;
                    default: ;
                endcase
            default: ;
        endcase
    end

    wire is_ecall  = insn == 32'h00000073;
    wire is_ebreak = insn == 32'h00100073;
    wire must_trap = !exists || (jumps && target[1]) || bad_address || is_ecall || is_ebreak;

    // Each kind of instruction has one reason to trap, if it exists.
    wire        traps = rvfi_trap;
    wire [31:0] cause = !exists ? 32'd2 : is_ebreak ? 32'd3 : is_ecall ? 32'd11
                      : is_load ? 32'd4 : is_store ? 32'd6 : 32'd0;
    wire [31:0] value = !exists ? insn : is_ebreak ? pc : is_ecall ? 32'd0
                      : (is_load || is_store) ? address : target;

    always @(posedge clock)
        if (reset) begin
            {mie, mpie} <= 2'b00;
            {mtvec, mscratch, mepc, mcause, mtval} <= 160'd0;
        end else if (rvfi_valid) begin
            if (traps) begin
                mepc   <= pc;
                mcause <= cause;
                mtval  <= value;
                mpie   <= mie;
                mie    <= 1'b0;
            end else if (is_mret) begin
                mie  <= mpie;
                mpie <= 1'b1;
            end else if (is_csr && csr_writes)
                case (insn[31:20])
                    12'h300: begin mie <= csr_new[3]; mpie <= csr_new[7]; end
                    12'h305: mtvec    <= csr_new & ~32'd3;
                    12'h340: mscratch <= csr_new;
                    12'h341: mepc     <= csr_new & ~32'd3;
                    12'h342: mcause   <= csr_new;
                    12'h343: mtval    <= csr_new;
                    default: ;
                endcase
        end

    // ---- the rules, for the instruction that finishes in the checked clock
    wire quiet = op == 7'b0001111 || (op == 7'b1110011 && !is_csr);
    always @* if (!reset && check) begin
        assume (rvfi_valid);
`ifdef TRAP_WHEN      // it traps exactly when it should
        assert (rvfi_trap == must_trap);
`endif
`ifdef TRAP_NEXT      // a trap goes to mtvec, MRET to mepc, other SYSTEM and FENCE to pc + 4
        if (traps)                assert (rvfi_pc_wdata == mtvec);
        else if (is_mret)         assert (rvfi_pc_wdata == mepc);
        else if (is_csr || quiet) assert (rvfi_pc_wdata == pc + 32'd4);
`endif
`ifdef TRAP_QUIET     // a trap writes no register and no memory. Nor do ECALL to WFI and FENCE
        if (traps || quiet)           assert (rvfi_rd_addr == 5'd0);
        if (traps || quiet || is_csr) assert (rvfi_mem_wmask == 4'd0 && rvfi_mem_rmask == 4'd0);
`endif
`ifdef CSR_READ       // an instruction that reads one of these CSRs gets the right value
        assume (!traps && is_csr && (`CSR_READ));
        assert (rvfi_rd_addr == insn[11:7]);
        assert (rvfi_rd_wdata == (insn[11:7] == 5'd0 ? 32'd0 : csr_old));
`endif
    end
endmodule
