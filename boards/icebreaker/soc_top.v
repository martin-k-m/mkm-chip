// Step 3: the small computer of riscv/fpga/soc.v (the RV32I core, 4 KiB of block
// RAM, the UART), with two probe pins added. It runs riscv/sw/soc/hello.c.
`default_nettype none
module top_soc #(
    parameter PROGRAM = "../../riscv/sw/soc/hello.hex"   // committed, no compiler needed
) (
    input  wire       clk,
    input  wire       btn_n,
    input  wire       uart_rx,
    output wire       uart_tx,
    output wire       ledg_n,
    output wire       ledr_n,
    output wire [1:0] probe                   // [0] copy of uart_tx, [1] copy of uart_rx
);
    soc #(.CLKS_PER_BIT(104), .PROGRAM(PROGRAM)) computer (
        .clk(clk), .btn_n(btn_n), .uart_rx(uart_rx), .uart_tx(uart_tx),
        .ledg_n(ledg_n), .ledr_n(ledr_n));
    assign probe = {uart_rx, uart_tx};
endmodule
