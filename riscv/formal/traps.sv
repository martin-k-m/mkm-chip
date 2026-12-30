// Traps and CSRs, checked against a second description of them. This module sees
// only the RVFI records: which instruction finished, with what register values and
// what effect. From them it keeps its own copy of the CSRs, as the privileged
// specification says they change, and compares. It never looks inside the core.
// tools/formal.py runs it as a riscv-formal check, one `define per rule below.
//
// The list of CSRs below is not taken from the core. It comes from the text of the
// privileged specification (machine.adoc, read on 24 Dec 2026): what it says must be
// there in a core with RV32, machine mode only, and none of the optional extensions.
// tools/traps.py asks Spike the same question for all 4,096 addresses.
//
// Where the specification leaves a choice, this is the choice of the core, and of
// Spike: mtval is the instruction word, the bad address, the pc of an EBREAK, or 0
// for an ECALL. A CSR that does not exist traps, which the specification does not
// demand ("reserved"). A misaligned address outside the memory counts as misaligned.
//
// TRAP_WHEN compares the decision to trap in the checked clock. The other rules take
// the core's own decision for the clocks before, which TRAP_WHEN checked there. That
// spares the solver a second adder and comparison for every clock of the history.
//
// With IRQ there is also the machine external interrupt. rvfi_intr marks the first instruction of its
// handler. The CSRs as that instruction sees them are the old ones with the interrupt applied: mepc
// must be the pc at which the program would have gone on, which is what rvfi_pc_wdata of the
// instruction before it said. The instruction that gave way has no record at all.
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
    // after_*: as the last instruction left them. Without it: as the instruction in this record sees them.
    reg         after_mie, after_mpie, meie;
    reg  [31:0] after_mepc, after_mcause, after_mtval, after_pc;
    wire        mie    = rvfi_intr ? 1'b0         : after_mie;
    wire        mpie   = rvfi_intr ? after_mie    : after_mpie;
    wire [31:0] mepc   = rvfi_intr ? after_pc     : after_mepc;
    wire [31:0] mcause = rvfi_intr ? 32'h8000000B : after_mcause;
    wire [31:0] mtval  = rvfi_intr ? 32'd0        : after_mtval;
    reg  [31:0] mtvec, mscratch;
    reg  [63:0] minstret;

    wire        is_csr     = op == 7'b1110011 && f3[1:0] != 2'b00;
    wire        csr_writes = f3[1:0] == 2'b01 || insn[19:15] != 5'd0;
    wire [31:0] csr_arg    = f3[2] ? {27'd0, insn[19:15]} : rs1;
    reg         csr_exists;
    reg         csr_fixed;                         // it always reads csr_old
    reg  [31:0] csr_old;
    always @* begin
        csr_exists = 1'b1;
        csr_fixed  = 1'b0;
        csr_old    = 32'd0;
        casez (insn[31:20])
            // "must be readable in any implementation", 0 is allowed
            12'hF11, 12'hF12, 12'hF13:                     // mvendorid, marchid, mimpid
                     csr_fixed = 1'b1;
            12'hF14: csr_fixed = 1'b1;                     // mhartid: one hart must have 0
            12'hF15: csr_fixed = 1'b1;                     // mconfigptr "must be implemented", 0: nothing there
            12'h301: begin                                 // misa: 32 bits, extension I
                csr_fixed = 1'b1;
                csr_old   = (32'd1 << 30) | (32'd1 << ("I" - "A"));
            end
            // mstatus "must be implemented". mstatush: "For RV32 only". Its fields are
            // the byte order, which is fixed here, and those of extensions
            12'h300: csr_old = 32'h1800 | (mpie << 7) | (mie << 3);
            12'h310: csr_fixed = 1'b1;
            // "must always be implemented": mtvec, mip, mie. Without interrupts mip and mie are 0
            12'h305: csr_old = mtvec;
`ifdef IRQ
            12'h304: csr_old = meie << 11;
            12'h344: ;                                     // the rule MIP looks at the value
`else
            12'h344, 12'h304: csr_fixed = 1'b1;
`endif
            // "must be implemented": mscratch, mepc, mcause. mtval: "read-write", no option to leave it out
            12'h340: csr_old = mscratch;
            12'h341: csr_old = mepc;
            12'h342: csr_old = mcause;
            12'h343: csr_old = mtval;
            // mcycle and minstret "have 64-bit precision on all RV32 and RV64 harts".
            // For RV32 the high halves have addresses of their own
            12'hB00, 12'hB80: ;                            // the rule MCYCLE looks at the value
            12'hB02: csr_old = minstret[31:0];
            12'hB82: csr_old = minstret[63:32];
            // "All counters must be implemented", but counter and selector may read 0.
            // mhpmcounter3 to 31, their high halves, mhpmevent3 to 31: numbers 0 to 2 are not theirs
            12'b1011_000?_????, 12'b1011_100?_????, 12'b0011_001?_????: begin
                csr_fixed  = insn[24:20] > 5'd2;
                csr_exists = csr_fixed;
            end
            // Left out. Optional: mcountinhibit, pmpcfg, pmpaddr. Only with user or
            // supervisor mode: mcounteren ("should not exist"), medeleg, mideleg, menvcfg.
            // Only with an extension: mhpmevent3h (Sscofpmf), cycle, instret (Zicntr), ...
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

    // ---- the addresses that exist
    wire can_fetch, can_load, can_store;
    memory_map code (.address(pc),      .log2len(2'd2),   .X(can_fetch));
    memory_map data (.address(address), .log2len(f3[1:0]), .R(can_load), .W(can_store));
    wire no_memory = (is_load && !can_load) || (is_store && !can_store);

    wire is_ecall  = insn == 32'h00000073;
    wire is_ebreak = insn == 32'h00100073;
    wire must_trap = !can_fetch || !exists || (jumps && target[1]) || bad_address || no_memory
                     || is_ecall || is_ebreak;

    // In the order of the specification's table of priorities.
    wire        traps = rvfi_trap;
    wire [31:0] cause = !can_fetch ? 32'd1 : !exists ? 32'd2 : is_ebreak ? 32'd3 : is_ecall ? 32'd11
                      : is_load ? (bad_address ? 32'd4 : 32'd5) : is_store ? (bad_address ? 32'd6 : 32'd7) : 32'd0;
    wire [31:0] value = !can_fetch ? pc : !exists ? insn : is_ebreak ? pc : is_ecall ? 32'd0
                      : (is_load || is_store) ? address : target;

    always @(posedge clock)
        if (reset) begin
            {after_mie, after_mpie, meie} <= 3'b000;
            {mtvec, mscratch, after_mepc, after_mcause, after_mtval} <= 160'd0;
            minstret <= 64'd0;
        end else if (rvfi_valid) begin
            after_pc     <= rvfi_pc_wdata;
            {after_mie, after_mpie, after_mepc, after_mcause, after_mtval} <= {mie, mpie, mepc, mcause, mtval};
            // Counts what retires. A written half replaces the count (Zicsr)
            if (!traps)
                case ({is_csr && csr_writes, insn[31:20]})
                    {1'b1, 12'hB02}: minstret[31:0]  <= csr_new;
                    {1'b1, 12'hB82}: minstret[63:32] <= csr_new;
                    default:         minstret <= minstret + 64'd1;
                endcase
            if (traps) begin
                after_mepc   <= pc;
                after_mcause <= cause;
                after_mtval  <= value;
                after_mpie   <= mie;
                after_mie    <= 1'b0;
            end else if (is_mret) begin
                after_mie  <= mpie;
                after_mpie <= 1'b1;
            end else if (is_csr && csr_writes)
                case (insn[31:20])
                    12'h300: begin after_mie <= csr_new[3]; after_mpie <= csr_new[7]; end
                    12'h304: meie     <= csr_new[11];
                    12'h305: mtvec    <= csr_new & ~32'd3;
                    12'h340: mscratch <= csr_new;
                    12'h341: after_mepc   <= csr_new & ~32'd3;
                    12'h342: after_mcause <= csr_new;
                    12'h343: after_mtval  <= csr_new;
                    default: ;
                endcase
        end

`ifdef MCYCLE
    // ---- mcycle: value in clock t = t + shift. An RVFI record does not say in which
    // clock the instruction was in EX, where CSRs are read. It leaves WB two moves of
    // the pipeline later, so EX was 2 clocks before the record at the latest. And not
    // before the record of the instruction two places ahead, which was in WB then. With
    // block RAM timing the pipeline moves in every clock, so the first bound is exact.
    reg  [63:0] now, record1, record2, shift_lo, shift_hi;
    reg         sure;                              // the bounds still say something
    wire [63:0] ex_hi = now - 64'd2;
`ifdef BLOCK_RAM_TIMING
    wire [63:0] ex_lo = ex_hi;
`else
    wire [63:0] ex_lo = record2;
`endif
    wire [63:0] value_lo = ex_lo + shift_lo, value_hi = ex_hi + shift_hi;
    wire        writes_low  = !traps && is_csr && csr_writes && insn[31:20] == 12'hB00;
    wire        writes_high = !traps && is_csr && csr_writes && insn[31:20] == 12'hB80;
    // What was written, seen from what was read, so that set and clear work too.
    wire [31:0] seen    = rvfi_rd_wdata;
    wire [31:0] written = f3[1:0] == 2'b01 ? csr_arg : f3[1:0] == 2'b10 ? seen | csr_arg : seen & ~csr_arg;
    wire        known   = f3[1:0] == 2'b01 || insn[11:7] != 5'd0;   // rd = x0 hides what was read
    wire [31:0] high    = value_lo[63:32];
    always @(posedge clock)
        if (reset) begin
            {now, record1, record2, shift_lo, shift_hi} <= 320'd0;
            sure <= 1'b1;
        end else begin
            now <= now + 64'd1;
            if (rvfi_valid) begin
                record1 <= now;
                record2 <= record1;
                if ((writes_low || writes_high) && (!known || high != value_hi[63:32])) sure <= 1'b0;
                if (writes_low) begin              // the next clock reads {high, written}
                    shift_lo <= {high, written} - ex_hi - 64'd1;
                    shift_hi <= {high, written} - ex_lo - 64'd1;
                end
                if (writes_high) begin
                    // The low half stands still for this one clock.
                    shift_lo <= shift_lo + {written - high, 32'd0} - 64'd1;
                    shift_hi <= shift_hi + {written - high, 32'd0} - 64'd1;
                end
            end
        end
`endif

`ifdef IRQ
    // The interrupt line two clocks ago, when with block RAM timing the instruction of this record was in EX.
    // The first instruction of a handler finishes three clocks later than the one that gave way would have.
    wire       line = rvfi_csr_mip_rdata[11];
    reg  [2:0] line_before;
    always @(posedge clock) line_before <= {line_before[1:0], line};
`endif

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
`ifdef IRQ_WHEN       // an interrupt comes only when it is allowed, and goes to mtvec
        if (rvfi_intr) assert (after_mie && meie && pc == mtvec);
`ifdef BLOCK_RAM_TIMING                            // and exactly when the line is up: never late, never lost
        if (rvfi_intr) assert (line_before[2]);
        else           assert (!(after_mie && meie && line));
`endif
`endif
`ifdef MIP            // mip shows the line in bit 11 and nothing else
        assume (!traps && is_csr && insn[31:20] == 12'h344 && insn[11:7] != 5'd0);
`ifdef BLOCK_RAM_TIMING
        assert (rvfi_rd_wdata == line << 11);
`else
        assert ((rvfi_rd_wdata & ~32'h800) == 32'd0);
`endif
`endif
`ifdef MCYCLE         // a read of mcycle or mcycleh gives the number of clocks
        assume (!traps && is_csr && insn[11:7] != 5'd0 && sure);
        assume (insn[31:20] == 12'hB00 || insn[31:20] == 12'hB80);
        if (insn[31:20] == 12'hB00)
            assert (rvfi_rd_wdata - value_lo[31:0] <= value_hi[31:0] - value_lo[31:0]);
        else
            assert (rvfi_rd_wdata == value_lo[63:32] || rvfi_rd_wdata == value_hi[63:32]);
`endif
`ifdef CSR_READ       // an instruction that reads one of these CSRs gets the right value
        assume (!traps && is_csr && (`CSR_READ));
        assert (rvfi_rd_addr == insn[11:7]);
        assert (rvfi_rd_wdata == (insn[11:7] == 5'd0 ? 32'd0 : csr_old));
`endif
    end
endmodule
