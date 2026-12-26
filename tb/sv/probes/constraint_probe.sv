// random with a constraint: 50 draws must all be 10, 11 or 12
`include "probe.svh"
module probe (input clk);
    `COUNTER
    class item;
        rand int x;
        constraint limits { x inside {[10:12]}; }
    endclass
    item it;
    int  bad = 0, refused = 0;
    initial begin
        it = new;
        repeat (50) begin
            if (it.randomize() == 0) refused++;
            if (it.x < 10 || it.x > 12) bad++;
        end
        if (bad == 0 && refused == 0) $display("FIRED");
        else $display("NOTE %0d of 50 draws outside the constraint, %0d refused", bad, refused);
    end
endmodule
