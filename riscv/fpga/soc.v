// A small computer for an iCEBreaker board (iCE40 UP5K): the RV32I core, block
// RAM and one serial port. The program is part of the FPGA configuration.
//
//   0x8000_0000  RAM, 4 KiB, code and data
//   0x1000_0000  write: send a byte. The store waits while the sender is busy.
//                read: the received byte, and forget it
//   0x1000_0004  read: bit 0 sender is free, bit 1 a byte was received,
//                bit 2 a byte was lost (overrun), bit 3 a byte had a bad stop bit.
//                Reading clears bits 2 and 3
//   0x1000_0008  write: bit 0 green LED, bit 1 red LED
//   0x1000_000c  nothing. A write does nothing, a read gives the state bits as at
//                0x1000_0004 but clears none
// Every other address traps in the core (causes 1, 5 and 7), so nothing here has to
// look at the upper address bits. Only fetches can still arrive from there. They read
// the RAM, which does no harm, and the core throws the answer away.
`default_nettype none
module soc #(
    parameter integer CLKS_PER_BIT = 104,     // 12 MHz / 115200 baud
    parameter integer PREDICT      = 1,       // for these four see rtl/rv32_core.v
    parameter integer LOAD_USE     = 1,
    parameter integer ALIGN_ADDER  = 1,
    parameter integer FORWARD      = 1,
    parameter         PROGRAM      = "hello.hex"
) (
    input  wire clk,                          // 12 MHz
    input  wire btn_n,                        // reset button, 0 = pressed
    input  wire uart_rx,
    output wire uart_tx,
    output wire ledg_n,                       // the LEDs light up at 0
    output wire ledr_n
);
    // Hold reset for 128 clocks (10 us) after configuration or a button press:
    // iCE40 block RAM must not be read in the first microseconds.
    reg [1:0] btn = 2'b00;
    reg [7:0] up  = 8'd0;
    wire      rst = !up[7];
    always @(posedge clk) begin
        btn <= {btn[0], btn_n};
        if (!btn[1]) up <= 8'd0;
        else if (rst) up <= up + 8'd1;
    end

    wire        imem_req, imem_ready, dmem_req, dmem_ready;
    reg         imem_rvalid, dmem_rvalid;
    wire [31:0] imem_addr, dmem_addr, dmem_wdata, imem_rdata, dmem_rdata;
    wire [3:0]  dmem_wstrb;

    rv32_core #(.RESET_PC(32'h8000_0000), .PREDICT(PREDICT), .LOAD_USE(LOAD_USE),
                .ALIGN_ADDER(ALIGN_ADDER), .FORWARD(FORWARD),
                .RAM_BITS(12), .IO_BASE(32'h1000_0000), .IO_BITS(4)) core (
        .clk(clk), .rst(rst), .irq(1'b0),
        .imem_req(imem_req), .imem_addr(imem_addr), .imem_ready(imem_ready),
        .imem_rvalid(imem_rvalid), .imem_rdata(imem_rdata),
        .dmem_req(dmem_req), .dmem_addr(dmem_addr), .dmem_wstrb(dmem_wstrb),
        .dmem_wdata(dmem_wdata), .dmem_ready(dmem_ready),
        .dmem_rvalid(dmem_rvalid), .dmem_rdata(dmem_rdata)
    );

    // ---- RAM: always ready, answers in the next clock -----------------------
    // One write port and two read ports. An iCE40 block RAM has one read port,
    // so the tools build two copies that are written together.
    reg [31:0] ram [0:1023];
    reg [31:0] ram_i, ram_d;
    initial $readmemh(PROGRAM, ram);

    wire is_ram = dmem_addr[31];
    integer b;
    always @(posedge clk) begin
        if (imem_req) ram_i <= ram[imem_addr[11:2]];
        if (dmem_req) ram_d <= ram[dmem_addr[11:2]];
        for (b = 0; b < 4; b = b + 1)
            if (dmem_req && is_ram && dmem_wstrb[b])
                ram[dmem_addr[11:2]][8*b +: 8] <= dmem_wdata[8*b +: 8];
    end
    assign imem_ready = 1'b1;
    assign imem_rdata = ram_i;

    // ---- serial port and LEDs -----------------------------------------------
    wire       is_store = dmem_wstrb != 4'b0000;
    wire       at_data  = !is_ram && dmem_addr[3:2] == 2'd0;
    wire       at_state = !is_ram && dmem_addr[3:2] == 2'd1;
    wire       at_leds  = !is_ram && dmem_addr[3:2] == 2'd2;
    wire       io_read  = dmem_req && !is_store;

    wire       tx_ready;
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) tx (
        .clk(clk), .rst(rst), .data(dmem_wdata[7:0]),
        .valid(dmem_req && at_data && is_store), .ready(tx_ready), .tx(uart_tx));
    assign dmem_ready = !(at_data && is_store) || tx_ready;

    wire [7:0] rx_data;
    wire       rx_valid, rx_err;
    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) rx (
        .clk(clk), .rst(rst), .rx(uart_rx),
        .data(rx_data), .valid(rx_valid), .frame_err(rx_err));

    reg  [7:0] rx_byte;
    reg        rx_full, rx_lost, rx_bad;
    reg  [1:0] leds;
    always @(posedge clk)
        if (rst) begin
            {rx_full, rx_lost, rx_bad} <= 3'b000;
            leds <= 2'b00;
        end else begin
            if (io_read && at_data)  rx_full <= 1'b0;
            if (io_read && at_state) {rx_lost, rx_bad} <= 2'b00;
            if (rx_valid) begin                  // a new byte wins over a read
                rx_byte <= rx_data;
                rx_full <= 1'b1;
                if (rx_full && !(io_read && at_data)) rx_lost <= 1'b1;
            end
            if (rx_err) rx_bad <= 1'b1;
            if (dmem_req && at_leds && dmem_wstrb[0]) leds <= dmem_wdata[1:0];
        end
    assign {ledr_n, ledg_n} = ~leds;

    // ---- the answer to a load -----------------------------------------------
    reg       from_ram;
    reg [7:0] io_data;
    always @(posedge clk) begin
        imem_rvalid <= imem_req && !rst;
        dmem_rvalid <= dmem_req && dmem_ready && !is_store && !rst;
        from_ram    <= is_ram;
        io_data     <= at_data ? rx_byte : {4'd0, rx_bad, rx_lost, rx_full, tx_ready};
    end
    assign dmem_rdata = from_ram ? ram_d : {24'd0, io_data};
endmodule
