// Machine-mode control registers: those that the privileged spec requires of a
// core with machine mode only. It allows these to be constant: mie and mip read 0
// because there are no interrupts, mstatush because memory is little-endian only,
// and the 29 event counters with their selectors because they count nothing.
// mcycle and minstret must be real 64-bit counters.
module rv32_csr (
    input  wire        clk,
    input  wire        rst,
    input  wire [11:0] addr,
    input  wire [1:0]  op,        // 1 = write, 2 = set bits, 3 = clear bits
    input  wire [31:0] operand,
    input  wire        access,    // a CSR instruction is in EX
    input  wire        write_req, // and it asks for a write
    output reg  [31:0] rdata,
    output wire        illegal,   // unknown address, or a write to a read-only one
    input  wire        trap,
    input  wire [3:0]  trap_cause,
    input  wire [31:0] trap_pc,
    input  wire [31:0] trap_val,
    input  wire        mret,
    input  wire        retire,    // the instruction in EX finishes and does not trap
    output reg  [31:0] mtvec,
    output reg  [31:0] mepc
);
    reg        mie, mpie;         // mstatus.MIE and mstatus.MPIE
    reg [31:0] mscratch, mcause, mtval;
    reg [63:0] mcycle, minstret;
    reg        known;

    // mhpmevent3 to 31 (0x323 to 0x33F), mhpmcounter3 to 31 (0xB03 to 0xB1F) and
    // their high halves (0xB83 to 0xB9F).
    wire event_counter = (addr[11:5] == 7'h19 || addr[11:5] == 7'h58 || addr[11:5] == 7'h5C) &&
                         addr[4:0] >= 5'd3;

    always @* begin
        known = 1'b1;
        case (addr)
            12'h300: rdata = {19'b0, 2'b11, 3'b0, mpie, 3'b0, mie, 3'b0}; // mstatus
            12'h301: rdata = 32'h40000100;                                // misa: RV32I
            12'h304, 12'h344: rdata = 32'd0;                              // mie, mip
            12'h305: rdata = mtvec;
            12'h310: rdata = 32'd0;                                       // mstatush
            12'h340: rdata = mscratch;
            12'h341: rdata = mepc;
            12'h342: rdata = mcause;
            12'h343: rdata = mtval;
            12'hF11, 12'hF12, 12'hF13, 12'hF14, 12'hF15: rdata = 32'd0;   // ids, mhartid
            12'hB00: rdata = mcycle[31:0];
            12'hB80: rdata = mcycle[63:32];
            12'hB02: rdata = minstret[31:0];
            12'hB82: rdata = minstret[63:32];
            default: begin rdata = 32'd0; known = event_counter; end
        endcase
    end

    // Address bits 11:10 = 11 mark a read-only register.
    assign illegal = access && (!known || (write_req && addr[11:10] == 2'b11));

    wire        do_write = access && write_req && !illegal;
    wire [31:0] wdata = (op == 2'd1) ? operand
                      : (op == 2'd2) ? (rdata | operand)
                      :                (rdata & ~operand);

    always @(posedge clk) begin
        if (rst) begin
            {mie, mpie} <= 2'b00;
            mtvec <= 32'd0; mepc <= 32'd0; mscratch <= 32'd0;
            mcause <= 32'd0; mtval <= 32'd0;
        end else if (trap) begin
            mpie   <= mie;
            mie    <= 1'b0;
            mepc   <= trap_pc;
            mcause <= {28'd0, trap_cause};
            mtval  <= trap_val;
        end else if (mret) begin
            mie  <= mpie;
            mpie <= 1'b1;
        end else if (do_write) begin
            case (addr)
                12'h300: {mpie, mie} <= {wdata[7], wdata[3]};
                12'h305: mtvec    <= {wdata[31:2], 2'b00};
                12'h340: mscratch <= wdata;
                12'h341: mepc     <= {wdata[31:2], 2'b00};
                12'h342: mcause   <= wdata;
                12'h343: mtval    <= wdata;
                default: ;                    // the constant ones: writes are ignored
            endcase
        end
    end

    // The counters. A write to either half replaces the count of that clock or
    // instruction, so the next instruction reads what was written.
    always @(posedge clk)
        if (rst)                               mcycle <= 64'd0;
        else if (do_write && addr == 12'hB00)  mcycle[31:0]  <= wdata;
        else if (do_write && addr == 12'hB80)  mcycle[63:32] <= wdata;
        else                                   mcycle <= mcycle + 64'd1;

    always @(posedge clk)
        if (rst)                               minstret <= 64'd0;
        else if (do_write && addr == 12'hB02)  minstret[31:0]  <= wdata;
        else if (do_write && addr == 12'hB82)  minstret[63:32] <= wdata;
        else if (retire)                       minstret <= minstret + 64'd1;
endmodule
