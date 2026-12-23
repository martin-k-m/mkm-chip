// The arithmetic unit. Combinational: no clock, no state.
// op = {alt, funct3}: funct3 comes straight from the instruction, and alt
// picks SUB over ADD and SRA over SRL (instruction bit 30).
module rv32_alu (
    input  wire [3:0]  op,
    input  wire [31:0] a,
    input  wire [31:0] b,
    output reg  [31:0] y
);
    wire signed [31:0] sa = a;
    wire signed [31:0] sb = b;
    wire signed [31:0] sra = sa >>> b[4:0];

    always @* begin
        case (op[2:0])
            3'b000:  y = op[3] ? a - b : a + b;
            3'b001:  y = a << b[4:0];
            3'b010:  y = {31'b0, sa < sb};
            3'b011:  y = {31'b0, a < b};
            3'b100:  y = a ^ b;
            3'b101:  y = op[3] ? sra : a >> b[4:0];
            3'b110:  y = a | b;
            default: y = a & b;
        endcase
    end
endmodule
