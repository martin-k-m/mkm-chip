// 31 registers of 32 bits, two read ports, one write port. x0 always reads 0.
// A value written in this clock is also visible to a read in this clock
// (the "bypass"), so WB can feed ID without a forwarding path in EX.
module rv32_regfile (
    input  wire        clk,
    input  wire [4:0]  ra1,
    input  wire [4:0]  ra2,
    output wire [31:0] rd1,
    output wire [31:0] rd2,
    input  wire        we,
    input  wire [4:0]  wa,
    input  wire [31:0] wd
);
    reg [31:0] regs [1:31];

    wire byp1 = we && (wa == ra1);
    wire byp2 = we && (wa == ra2);
    assign rd1 = (ra1 == 5'd0) ? 32'd0 : byp1 ? wd : regs[ra1];
    assign rd2 = (ra2 == 5'd0) ? 32'd0 : byp2 ? wd : regs[ra2];

    always @(posedge clk)
        if (we && wa != 5'd0) regs[wa] <= wd;
endmodule
