// The core as riscv-formal sees it, between two memories that do whatever the
// solver likes within the handshake of rtl/rv32_core.v: refuse a request for any
// time, answer a read in any later clock, with any value. Outside rvalid the data
// is junk. The checks do not depend on a program or on what a memory holds. Only
// bus_imem and bus_dmem tie the values at one address together.
module rvfi_wrapper (
    input clock,
    input reset,
    `RVFI_OUTPUTS
    `RVFI_BUS_OUTPUTS
);
    (* keep *) wire [31:0] imem_addr, dmem_addr, dmem_wdata;
    (* keep *) wire        imem_req, dmem_req;
    (* keep *) wire [3:0]  dmem_wstrb;

    // The solver picks a new value for each of these in every clock.
    (* keep *) `rvformal_rand_reg        imem_accept, imem_answer, dmem_accept, dmem_answer;
    (* keep *) `rvformal_rand_reg [31:0] imem_free, dmem_free;

    (* keep *) `rvformal_rand_reg        irq_free;
`ifdef IRQ                            // the interrupt line does what the solver likes
    wire irq = irq_free;
    localparam IRQ = 1;
`else
    wire irq = 1'b0;
    localparam IRQ = 0;
`endif

    // A read was taken and not answered yet, and the value that it will get.
    (* keep *) reg        imem_owed, dmem_owed;
    (* keep *) reg [31:0] imem_value, dmem_value;

`ifdef BLOCK_RAM_TIMING               // always ready, the answer in the next clock
    wire imem_ready = 1'b1, imem_rvalid = imem_owed;
    wire dmem_ready = 1'b1, dmem_rvalid = dmem_owed;
`else
    wire imem_ready = imem_accept, imem_rvalid = imem_owed && imem_answer;
    wire dmem_ready = dmem_accept, dmem_rvalid = dmem_owed && dmem_answer;
`endif
    wire [31:0] imem_rdata = imem_rvalid ? imem_value : imem_free;
    wire [31:0] dmem_rdata = dmem_rvalid ? dmem_value : dmem_free;

    wire imem_taken = imem_req && imem_ready;
    wire dmem_taken = dmem_req && dmem_ready;
    wire dmem_read  = dmem_taken && dmem_wstrb == 4'd0;

    always @(posedge clock) begin
        imem_owed <= !reset && (imem_taken || (imem_owed && !imem_rvalid));
        dmem_owed <= !reset && (dmem_read  || (dmem_owed && !dmem_rvalid));
        if (imem_taken) imem_value <= imem_free;
        if (dmem_read)  dmem_value <= dmem_free;
    end

`ifdef LOAD_USE_2                     // the setting of the computer with CAN
    rv32_core #(.LOAD_USE(2), .IRQ(IRQ)) dut (
`else
    rv32_core #(.IRQ(IRQ)) dut (      // default parameters: the predictor is on
`endif
        .clk(clock), .rst(reset), .irq(irq),
        .imem_req(imem_req), .imem_addr(imem_addr), .imem_ready(imem_ready),
        .imem_rvalid(imem_rvalid), .imem_rdata(imem_rdata),
        .dmem_req(dmem_req), .dmem_addr(dmem_addr), .dmem_wstrb(dmem_wstrb),
        .dmem_wdata(dmem_wdata), .dmem_ready(dmem_ready),
        .dmem_rvalid(dmem_rvalid), .dmem_rdata(dmem_rdata),
        `RVFI_CONN32
    );

`ifdef RISCV_FORMAL_BUS
    wire dmem_exists;
    memory_map map (.address({dmem_addr[31:2], 2'b00}), .log2len(2'd2), .R(dmem_exists));

    // Our own rules, part of bus_imem and bus_dmem. The first two are the core's
    // side of the handshake. The third: the data memory never sees an address that does
    // not exist. riscv-formal looks at the writes of a trapped
    // instruction only for the all-zero word (ill), so not for a misaligned store.
    always @* if (!reset) begin
        one_open_fetch: assert (!(imem_req && imem_owed && !imem_rvalid));
        one_open_load:  assert (!(dmem_req && dmem_owed && !dmem_rvalid));
        no_access_outside: assert (!dmem_req || dmem_exists);
        if (rvfi_valid && rvfi_trap) begin
            trap_writes_no_memory:   assert (rvfi_mem_wmask == 4'd0);
            trap_writes_no_register: assert (rvfi_rd_addr == 5'd0);
        end
    end

    // The data memory sees each load and store of the reported instructions once, and no other. An
    // access that is taken belongs to the instruction that is in WB from the next clock on.
    // Without this rule an interrupted store that goes out anyway would only be noticed if its
    // address does not exist.
    reg         open;
    reg  [69:0] access;
    wire [69:0] taken    = {dmem_addr[31:2], {4{dmem_read}}, dmem_wstrb, dmem_read ? 32'd0 : dmem_wdata};
    wire        touches  = (rvfi_mem_rmask | rvfi_mem_wmask) != 4'd0;
    wire [69:0] reported = {rvfi_mem_addr[31:2], rvfi_mem_rmask, rvfi_mem_wmask,
                            rvfi_mem_rmask != 4'd0 ? 32'd0 : rvfi_mem_wdata};
    always @(posedge clock) begin
        if (reset) open <= 1'b0;
        else       open <= dmem_taken || (open && !rvfi_valid);
        if (dmem_taken) access <= taken;
    end
    always @* if (!reset) begin
        if (rvfi_valid) access_once_and_reported: assert (open == touches);
        if (rvfi_valid && touches) access_as_reported: assert (access == reported);
        if (dmem_taken) one_access_at_a_time: assert (!open || rvfi_valid);
    end

    // What the two memories did. Port 1 is data, port 0 instructions. A request
    // counts in the clock in which it is taken, with the value it will be answered.
    assign rvfi_bus_valid = {dmem_taken, imem_taken};
    assign rvfi_bus_insn  = 2'b01;
    assign rvfi_bus_data  = 2'b10;
    assign rvfi_bus_fault = 2'b00;
    assign rvfi_bus_addr  = {dmem_addr[31:2], 2'b00, imem_addr};
    assign rvfi_bus_rmask = {{4{dmem_read}}, 4'b1111};
    assign rvfi_bus_wmask = {dmem_wstrb, 4'b0000};
    assign rvfi_bus_rdata = {dmem_free, imem_free};
    assign rvfi_bus_wdata = {dmem_wdata, 32'd0};
`endif
endmodule
