// The addresses that exist in the small computer, written from the table in
// fpga/soc.v and not from the core: 4 KiB of RAM and 16 bytes of devices.
// riscv-formal asks this module in its instruction checks (RISCV_FORMAL_PMA_MAP):
// an instruction or an access from elsewhere must trap and change nothing.
// formal/traps.sv asks it too, for the cause.
module memory_map (input [31:0] address, input [1:0] log2len, output R, W, X);
    wire [31:0] last = address + (32'd1 << log2len) - 32'd1;
    wire ram = address >= 32'h8000_0000 && last <= 32'h8000_0FFF;
    wire io  = address >= 32'h1000_0000 && last <= 32'h1000_000F;
    assign R = ram || io;
    assign W = ram || io;
    assign X = ram;
endmodule
