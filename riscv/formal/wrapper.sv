// The core as riscv-formal sees it. The memories are not modelled: in every
// clock both read ports return any value the solver likes. So the checks do not
// depend on a program or on what a memory holds. Only bus_imem and bus_dmem
// tie the values at one address together (the RISCV_FORMAL_BUS part).
module rvfi_wrapper (
    input clock,
    input reset,
    `RVFI_OUTPUTS
    `RVFI_BUS_OUTPUTS
);
    (* keep *) `rvformal_rand_reg [31:0] imem_rdata;
    (* keep *) `rvformal_rand_reg [31:0] dmem_rdata;
    (* keep *) wire [31:0] imem_addr, dmem_addr, dmem_wdata;
    (* keep *) wire        dmem_re;
    (* keep *) wire [3:0]  dmem_wstrb;

    rv32_core dut (                   // default parameters: the predictor is on
        .clk(clock), .rst(reset),
        .imem_addr(imem_addr), .imem_rdata(imem_rdata),
        .dmem_addr(dmem_addr), .dmem_re(dmem_re), .dmem_wstrb(dmem_wstrb),
        .dmem_wdata(dmem_wdata), .dmem_rdata(dmem_rdata),
        `RVFI_CONN32
    );

`ifdef CHECK_TRAP_WRITES
    // Our own rule, part of bus_dmem. riscv-formal looks at the writes of a trapped
    // instruction only for the all-zero word (ill), so not for a misaligned store.
    always @* if (!reset && rvfi_valid && rvfi_trap) begin
        trap_writes_no_memory:   assert (rvfi_mem_wmask == 4'd0);
        trap_writes_no_register: assert (rvfi_rd_addr == 5'd0);
    end
`endif

`ifdef RISCV_FORMAL_BUS
    // Port 1 is the data memory, port 0 the instruction memory.
    assign rvfi_bus_valid = {dmem_re || dmem_wstrb != 4'd0, 1'b1};
    assign rvfi_bus_insn  = 2'b01;
    assign rvfi_bus_data  = 2'b10;
    assign rvfi_bus_fault = 2'b00;
    assign rvfi_bus_addr  = {dmem_addr[31:2], 2'b00, imem_addr};
    assign rvfi_bus_rmask = {{4{dmem_re}}, 4'b1111};
    assign rvfi_bus_wmask = {dmem_wstrb, 4'b0000};
    assign rvfi_bus_rdata = {dmem_rdata, imem_rdata};
    assign rvfi_bus_wdata = {dmem_wdata, 32'd0};
`endif
endmodule
