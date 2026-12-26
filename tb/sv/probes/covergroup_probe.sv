// covergroup: 1 of 4 bins is hit, so the coverage must read 25 %
`include "probe.svh"
module probe (input clk);
    `COUNTER
    covergroup cg;
        coverpoint n[1:0] { bins b[] = {0, 1, 2, 3}; }
    endgroup
    cg c = new;
    initial begin
        #1 c.sample();
        #1 if (c.get_inst_coverage() > 24.0 && c.get_inst_coverage() < 26.0) $display("FIRED");
    end
endmodule
