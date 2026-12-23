// uart_tx_fifo: a fast system clock hands bytes to a UART transmitter on its own,
// slower or unrelated, clock. The async FIFO sits between the two.
//
// System side: put a byte on `data` and raise `valid`. It is taken on a sys_clk edge
// where `valid` and `ready` are both 1. `ready` is low while the FIFO is full.
// UART side: the transmitter takes the oldest byte whenever it is idle.
// Hold both resets together before use (see rtl/async_fifo.v).
module uart_tx_fifo #(
    parameter integer CLKS_PER_BIT = 16,   // uart_clk cycles per bit
    parameter integer AW           = 4     // FIFO depth is 2**AW bytes
) (
    input  wire       sys_clk,
    input  wire       sys_rst,
    input  wire [7:0] data,
    input  wire       valid,
    output wire       ready,

    input  wire       uart_clk,
    input  wire       uart_rst,
    output wire       tx
);
    wire       full;
    wire       empty;
    wire [7:0] head;       // oldest byte in the FIFO
    wire       tx_ready;

    assign ready = !full && !sys_rst;

    async_fifo #(.WIDTH(8), .AW(AW)) fifo (
        .wclk(sys_clk),  .wrst(sys_rst),  .winc(valid),    .wdata(data), .wfull(full),
        .rclk(uart_clk), .rrst(uart_rst), .rinc(tx_ready), .rdata(head), .rempty(empty));

    // The transmitter takes a byte when valid and ready are both 1. The FIFO removes
    // it on the same edge, because rinc is tx_ready and the FIFO ignores rinc when empty.
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) tx_i (
        .clk(uart_clk), .rst(uart_rst), .data(head), .valid(!empty), .ready(tx_ready), .tx(tx));
endmodule
