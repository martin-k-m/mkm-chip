// The small computer of soc.v with a CAN node (can/rtl/can_regs.v) and more RAM, for an iCE40 UP5K.
// A file of its own, so that the measured numbers of soc.v stay what they are.
//
//   0x8000_0000  8 KiB of block RAM for the program. Only the instruction port reads it
//   0x8000_2000  1 KiB of block RAM for constants, for loads and stores
//   0x8000_4000  48 KiB in the chip's big single-port memories (SPRAM) for data and the stack.
//                Nothing is in it at the start, not even zeros
// The first two are part of the FPGA configuration. soc.v has one RAM for everything, built twice
// because both ports read it. ISO-TP does not fit in that, and there is no room for more.
//
//   0x1000_0000  serial port, 0x1000_0004 its state, 0x1000_0008 the LEDs: as in soc.v
//   0x1000_0020  the eight words of the CAN node, see can_regs.v. A store that is not a whole
//                word does nothing
//   the rest of 0x1000_0000 to 0x1000_003f: stores do nothing, loads give the state of the serial port
// Every other address outside the 64 KiB from 0x8000_0000 traps in the core. Inside there are gaps
// that do not trap: a load below 0x8000_4000 always reads the 1 KiB of constants, a store to the program
// does nothing, and a jump to 0x8000_2000 or above lands in the 8 KiB of program again.
`default_nettype none
module soc_can #(
    parameter integer CLKS_PER_BIT = 104,     // 12 MHz / 115200 baud
    parameter integer PREDICT      = 1,       // for these five see rtl/rv32_core.v
    parameter integer LOAD_USE     = 2,       // 1 as in soc.v is too slow here, see CAN.md
    parameter integer ALIGN_ADDER  = 1,
    parameter integer FORWARD      = 1,
    parameter integer IRQ          = 1,       // 1: a received CAN frame interrupts the program
    parameter         PROGRAM      = "two.text.hex",
    parameter         CONSTANTS    = "two.data.hex"
) (
    input  wire clk,                          // 12 MHz
    input  wire btn_n,                        // reset button, 0 = pressed
    input  wire uart_rx,
    output wire uart_tx,
    output wire ledg_n,                       // the LEDs light up at 0
    output wire ledr_n,
    input  wire can_rx,                       // to and from a CAN transceiver, 0 = dominant
    output wire can_tx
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
    wire        can_irq;                      // a received frame waits, see can_regs.v

    rv32_core #(.RESET_PC(32'h8000_0000), .PREDICT(PREDICT), .LOAD_USE(LOAD_USE),
                .ALIGN_ADDER(ALIGN_ADDER), .FORWARD(FORWARD),
                .RAM_BITS(16), .IO_BASE(32'h1000_0000), .IO_BITS(6), .IRQ(IRQ)) core (
        .clk(clk), .rst(rst), .irq(can_irq),
        .imem_req(imem_req), .imem_addr(imem_addr), .imem_ready(imem_ready),
        .imem_rvalid(imem_rvalid), .imem_rdata(imem_rdata),
        .dmem_req(dmem_req), .dmem_addr(dmem_addr), .dmem_wstrb(dmem_wstrb),
        .dmem_wdata(dmem_wdata), .dmem_ready(dmem_ready),
        .dmem_rvalid(dmem_rvalid), .dmem_rdata(dmem_rdata)
    );

    // ---- the three memories: always ready, answer in the next clock ----------
    wire is_store = dmem_wstrb != 4'b0000;
    wire is_ram   = dmem_addr[31];
    wire is_big   = is_ram && dmem_addr[15:14] != 2'd0;
    wire is_const = is_ram && dmem_addr[15:13] == 3'd1;

    reg [31:0] program_ram [0:2047];
    reg [31:0] ram_i;
    initial $readmemh(PROGRAM, program_ram);
    always @(posedge clk) if (imem_req) ram_i <= program_ram[imem_addr[12:2]];

    reg [31:0] const_ram [0:255];
    reg [31:0] const_d;
    initial $readmemh(CONSTANTS, const_ram);
    integer b;
    always @(posedge clk)
        if (dmem_req) begin
            const_d <= const_ram[dmem_addr[9:2]];
            for (b = 0; b < 4; b = b + 1)
                if (is_const && dmem_wstrb[b]) const_ram[dmem_addr[9:2]][8*b +: 8] <= dmem_wdata[8*b +: 8];
        end

    // One port for loads and stores. The lowest 16 KiB lie under the other two and are not used.
    reg [31:0] big_ram [0:16383];
    reg [31:0] big_d;
    integer c;
    always @(posedge clk)
        if (dmem_req) begin
            if (!is_store) big_d <= big_ram[dmem_addr[15:2]];
            for (c = 0; c < 4; c = c + 1)
                if (is_big && dmem_wstrb[c]) big_ram[dmem_addr[15:2]][8*c +: 8] <= dmem_wdata[8*c +: 8];
        end
    assign imem_ready = 1'b1;
    assign imem_rdata = ram_i;

    // ---- serial port and LEDs -----------------------------------------------
    wire       at_can   = !is_ram && dmem_addr[5];
    wire       at_data  = !is_ram && dmem_addr[5:2] == 4'd0;
    wire       at_state = !is_ram && dmem_addr[5:2] == 4'd1;
    wire       at_leds  = !is_ram && dmem_addr[5:2] == 4'd2;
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

    // ---- CAN -----------------------------------------------------------------
    wire [31:0] can_d;
    can_regs can (
        .clk(clk), .rst(rst), .write(dmem_req && at_can && (&dmem_wstrb)), .read(io_read && at_can),
        .addr(dmem_addr[4:2]), .wdata(dmem_wdata), .rdata(can_d), .irq(can_irq), .can_rx(can_rx), .can_tx(can_tx));

    // ---- the answer to a load -----------------------------------------------
    reg       from_ram, from_big, from_can;
    reg [7:0] io_data;
    always @(posedge clk) begin
        imem_rvalid <= imem_req && !rst;
        dmem_rvalid <= dmem_req && dmem_ready && !is_store && !rst;
        {from_ram, from_big, from_can} <= {is_ram, is_big, at_can};
        io_data     <= at_data ? rx_byte : {4'd0, rx_bad, rx_lost, rx_full, tx_ready};
    end
    assign dmem_rdata = from_big ? big_d : from_ram ? const_d : from_can ? can_d : {24'd0, io_data};
endmodule
