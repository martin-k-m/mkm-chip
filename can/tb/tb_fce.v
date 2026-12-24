// tb_fce: the error counters alone. A line of the input file holds the pins and for how many bits.
//   clear tx error in_flag no_ack arb_stuff dom_passive dom_first dom_eight ok bit recover, count
// `clear` is a reset before the line. After each line the log gets both counters and both states.
// With +PULSE there is no input file. The node goes bus-off, with 16 clocks per bit, and `recover` is high for one
// clock, at each of the 16 places in a bit. The log gets the place (0: together with the sample) and how many
// recessive bits were read after it until the node was back, or -1 if that took more than 2000.
// tools/fce.py makes the lines and judges.
`timescale 1ns / 1ps
module tb_fce;
    reg        clk = 0, rst = 1, sample = 0, clear;
    reg        is_tx = 0, err = 0, in_flag = 0, no_ack = 0, arb_stuff = 0;
    reg        dom_passive = 0, dom_first = 0, dom_eight = 0, ok = 0, bit_val = 1, recover = 0;
    wire [8:0] tec;
    wire [7:0] rec;
    wire       passive, bus_off;
    always #5 clk = ~clk;

    can_fce dut (.clk(clk), .rst(rst), .sample(sample), .bit_val(bit_val), .is_tx(is_tx), .err(err),
        .in_flag(in_flag), .no_ack(no_ack), .arb_stuff(arb_stuff), .dom_passive(dom_passive),
        .dom_first(dom_first), .dom_eight(dom_eight), .ok(ok), .recover(recover),
        .tec(tec), .rec(rec), .passive(passive), .bus_off(bus_off));

    reg [8*256-1:0] in_name, out_name;
    reg [11:0]      pins;
    integer         fin, fout, count, i, place, clocks;

    task pulses;
        for (place = 0; place < 16; place = place + 1) begin
            {is_tx, err, bit_val, recover, sample} = 5'b00100;
            rst = 1; @(negedge clk);
            rst = 0; is_tx = 1; err = 1; repeat (32) @(negedge clk);
            is_tx = 0; err = 0;
            count = 0;
            for (clocks = 0; bus_off && count <= 2000; clocks = clocks + 1) begin
                sample  = (clocks % 16 == 0);
                recover = (clocks == 48 + place);
                if (sample && clocks > 48 + place) count = count + 1;
                @(negedge clk);
            end
            $fdisplay(fout, "%0d %0d", place, bus_off ? -1 : count);
        end
    endtask

    initial begin
        if ($test$plusargs("PULSE")) in_name = "/dev/null";
        else if (!$value$plusargs("IN=%s", in_name)) in_name = 0;
        if (in_name == 0 || !$value$plusargs("OUT=%s", out_name)) begin
            $display("need +IN +OUT");
            $finish;
        end
        fin  = $fopen(in_name, "r");
        fout = $fopen(out_name, "w");
        repeat (3) @(negedge clk);
        rst = 0;
        while ($fscanf(fin, "%b %d", pins, count) == 2) begin
            clear = pins[11];
            if (clear) begin
                rst = 1; @(negedge clk);
                rst = 0;
            end
            for (i = 0; i < count; i = i + 1) begin
                {is_tx, err, in_flag, no_ack, arb_stuff, dom_passive, dom_first, dom_eight, ok, bit_val, recover} = pins[10:0];
                sample = 1; @(negedge clk);
                // Between two bits nothing may count. `recover` is for one bit here. Held longer it would also
                // ask in the clock after the error that leads to bus-off.
                sample = 0; {err, dom_passive, dom_first, dom_eight, ok, recover} = 0; bit_val = ~bit_val; @(negedge clk);
            end
            $fdisplay(fout, "%0d %0d %b %b", tec, rec, passive, bus_off);
        end
        if ($test$plusargs("PULSE")) pulses;
        $fdisplay(fout, "END");
        $fclose(fout);
        $finish;
    end
endmodule
