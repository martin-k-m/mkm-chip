// a queue: push_back, pop_front, size
`include "probe.svh"
module probe (input clk);
    `COUNTER
    int q[$];
    initial begin
        q.push_back(4); q.push_back(9);
        if (q.pop_front() == 4 && q.size() == 1) $display("FIRED"); else $display("FALSE");
    end
endmodule
