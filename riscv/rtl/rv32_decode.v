// Turns one instruction word into control signals. Combinational.
// Anything that is not a known RV32I, Zicsr or Zifencei encoding is illegal.
module rv32_decode (
    input  wire [31:0] insn,
    output reg  [31:0] imm,
    output reg  [3:0]  alu_op,
    output reg         a_pc,      // ALU input a is the pc
    output reg         a_zero,    // ALU input a is 0 (LUI)
    output reg         b_imm,     // ALU input b is the immediate
    output reg         use_rs1,   // the instruction really reads rs1
    output reg         use_rs2,   // the instruction really reads rs2
    output reg         rd_we,
    output reg         branch,
    output reg         jal,
    output reg         jalr,
    output reg         load,
    output reg         store,
    output reg         csr,
    output reg         ecall,
    output reg         ebreak,
    output reg         mret,
    output reg         fence_i,
    output reg         illegal
);
    wire [6:0] opcode = insn[6:0];
    wire [2:0] f3     = insn[14:12];
    wire [6:0] f7     = insn[31:25];

    wire [31:0] imm_i = {{20{insn[31]}}, insn[31:20]};
    wire [31:0] imm_s = {{20{insn[31]}}, insn[31:25], insn[11:7]};
    wire [31:0] imm_b = {{19{insn[31]}}, insn[31], insn[7], insn[30:25], insn[11:8], 1'b0};
    wire [31:0] imm_u = {insn[31:12], 12'b0};
    wire [31:0] imm_j = {{11{insn[31]}}, insn[31], insn[19:12], insn[20], insn[30:21], 1'b0};

    always @* begin
        imm = imm_i;
        alu_op = 4'b0000;                     // ADD unless the instruction says otherwise
        {a_pc, a_zero, b_imm, use_rs1, use_rs2, rd_we} = 6'b0;
        {branch, jal, jalr, load, store, csr} = 6'b0;
        {ecall, ebreak, mret, fence_i, illegal} = 5'b0;

        case (opcode)
            7'b0110111: begin                 // LUI
                imm = imm_u; a_zero = 1; b_imm = 1; rd_we = 1;
            end
            7'b0010111: begin                 // AUIPC
                imm = imm_u; a_pc = 1; b_imm = 1; rd_we = 1;
            end
            7'b1101111: begin                 // JAL
                imm = imm_j; jal = 1; rd_we = 1;
            end
            7'b1100111: begin                 // JALR
                jalr = 1; use_rs1 = 1; rd_we = 1;
                illegal = (f3 != 3'b000);
            end
            7'b1100011: begin                 // BEQ BNE BLT BGE BLTU BGEU
                imm = imm_b; branch = 1; use_rs1 = 1; use_rs2 = 1;
                illegal = (f3[2:1] == 2'b01);
            end
            7'b0000011: begin                 // LB LH LW LBU LHU
                load = 1; b_imm = 1; use_rs1 = 1; rd_we = 1;
                illegal = (f3 == 3'b011) || (f3[2:1] == 2'b11);
            end
            7'b0100011: begin                 // SB SH SW
                imm = imm_s; store = 1; b_imm = 1; use_rs1 = 1; use_rs2 = 1;
                illegal = (f3 > 3'b010);
            end
            7'b0010011: begin                 // ADDI and friends
                b_imm = 1; use_rs1 = 1; rd_we = 1;
                alu_op = {(f3 == 3'b101) && insn[30], f3};
                illegal = (f3 == 3'b001 && f7 != 7'b0000000) ||
                          (f3 == 3'b101 && f7 != 7'b0000000 && f7 != 7'b0100000);
            end
            7'b0110011: begin                 // ADD and friends
                use_rs1 = 1; use_rs2 = 1; rd_we = 1;
                alu_op = {insn[30], f3};
                illegal = !(f7 == 7'b0000000 ||
                           (f7 == 7'b0100000 && (f3 == 3'b000 || f3 == 3'b101)));
            end
            7'b0001111: begin                 // FENCE (a no-op here), FENCE.I
                fence_i = (f3 == 3'b001);
                illegal = (f3 > 3'b001);
            end
            7'b1110011: begin                 // SYSTEM
                if (f3 == 3'b000) begin
                    case (insn)
                        32'h00000073: ecall = 1;
                        32'h00100073: ebreak = 1;
                        32'h30200073: mret = 1;
                        32'h10500073: ;       // WFI: allowed to be a no-op
                        default:      illegal = 1;
                    endcase
                end else begin                // CSRRW CSRRS CSRRC and the immediate forms
                    csr = 1; rd_we = 1; use_rs1 = !f3[2];
                    illegal = (f3 == 3'b100);
                end
            end
            default: illegal = 1;
        endcase
    end
endmodule
