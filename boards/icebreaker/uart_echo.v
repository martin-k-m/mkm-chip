// Step 2: every byte that arrives is sent back, unchanged. 115200 baud, 8N1.
// The UART is rtl/uart_tx.v and rtl/uart_rx.v of this repository.
`default_nettype none
module top_uart #(
    parameter integer CLKS_PER_BIT = 104      // 12 MHz / 104 = 115,385 baud
) (
    input  wire       clk,
    input  wire       btn_n,                  // reset
    input  wire       uart_rx,
    output wire       uart_tx,
    output wire       ledg_n,                 // lit at 0: changes state at each byte
    output wire       ledr_n,                 // lit at 0: a byte was lost or broken
    output wire [1:0] probe                   // [0] copy of uart_tx, [1] copy of uart_rx
);
    reg [1:0] btn = 2'b00;
    reg [7:0] up  = 8'd0;                     // hold reset for 128 clocks
    wire      rst = !up[7];
    always @(posedge clk) begin
        btn <= {btn[0], btn_n};
        if (!btn[1]) up <= 8'd0;
        else if (rst) up <= up + 8'd1;
    end

    wire [7:0] rx_data;
    wire       rx_valid, rx_err, tx_ready;
    reg  [7:0] held;                          // one byte of buffer
    reg        full, seen, bad;

    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) rx (
        .clk(clk), .rst(rst), .rx(uart_rx),
        .data(rx_data), .valid(rx_valid), .frame_err(rx_err));
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) tx (
        .clk(clk), .rst(rst), .data(held), .valid(full), .ready(tx_ready), .tx(uart_tx));

    always @(posedge clk)
        if (rst) {full, seen, bad} <= 3'b000;
        else begin
            if (full && tx_ready) full <= 1'b0;
            if (rx_valid) begin
                held <= rx_data;
                full <= 1'b1;
                seen <= !seen;
                if (full && !tx_ready) bad <= 1'b1;
            end
            if (rx_err) bad <= 1'b1;
        end

    assign ledg_n = !seen;
    assign ledr_n = !bad;
    assign probe  = {uart_rx, uart_tx};
endmodule
