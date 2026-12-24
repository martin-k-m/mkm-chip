// can_fce: fault confinement entity, the two error counters and what follows from them.
//
// Every node counts its errors. A node with many errors must disturb the others less and
// less: first it may not send dominant error flags any more (error passive), then it may not
// send at all (bus-off). The rule numbers are those of the Bosch CAN 2.0 specification, Part B,
// chapter 8.
//
// This block knows nothing about frames. It gets events, each high for one clock and never two
// at the same time, and applies the rules:
//   err          an error was detected. An error flag starts at the next bit
//     in_flag    it is a bit error inside an active error flag or an overload flag
//     no_ack     it is a missing ACK
//     arb_stuff  it is a stuff bit in the arbitration field, sent recessive, read dominant
//   dom_passive  a dominant bit inside this node's passive error flag
//   dom_first    the first bit after this node's error flag is dominant
//   dom_eight    8 dominant bits in a row after this node's flag, or 8 more
//   ok           a transmitter reached the end of its frame, or a receiver sent its ACK
// `is_tx` is the role, and it must stay until the error or overload frame is over.
//
// The outputs change one clock after the event. At the event itself they still show the
// state before it. That is what rule 9 asks for: the error that makes a node passive
// is still signalled with an active flag.
//
// Bus-off lasts until the software asks for recovery and the bus then was recessive for 128 times 11
// bits. `recover` high for one clock is enough, but only while the node is bus-off. Other frames may come in between.
module can_fce (
    input  wire       clk,
    input  wire       rst,
    input  wire       sample,
    input  wire       bit_val,
    input  wire       is_tx,
    input  wire       err,
    input  wire       in_flag,
    input  wire       no_ack,
    input  wire       arb_stuff,
    input  wire       dom_passive,
    input  wire       dom_first,
    input  wire       dom_eight,
    input  wire       ok,
    input  wire       recover,
    output reg  [8:0] tec,
    output reg  [7:0] rec,
    output wire       passive,
    output wire       bus_off
);
    reg       owed;          // an error-passive sender got no ACK: 8 are due if a dominant bit follows
    reg       asked;         // recover was high since the node went bus-off
    reg       recovering;
    reg [3:0] run;           // recessive bits in this group
    reg [6:0] groups;

    assign bus_off = tec[8];                                     // rule 10: 256 or more
    assign passive = tec[8] | tec[7] | rec[7];                   // rules 9 and 11: 128 or more

    // rule 3 with its two exceptions, rule 4 (an error in the flag) and rule 6
    wire tx_8 = is_tx & ((err & ~(no_ack & passive) & ~arb_stuff) | (dom_passive & owed) | dom_eight);
    wire rx_1 = ~is_tx & err & ~in_flag;                         // rule 1
    wire rx_8 = ~is_tx & ((err & in_flag) | dom_first | dom_eight);     // rules 5, 2 and 6

    always @(posedge clk) begin
        if (rst) begin
            tec        <= 9'd0;
            rec        <= 8'd0;
            owed       <= 1'b0;
            asked      <= 1'b0;
            recovering <= 1'b0;
            run        <= 4'd0;
            groups     <= 7'd0;
        end else if (bus_off) begin                              // rule 12
            owed  <= 1'b0;
            asked <= asked | recover;
            if (sample & ~recovering) begin
                recovering <= recover | asked;
                run        <= 4'd0;
                groups     <= 7'd0;
            end else if (sample) begin
                if (!bit_val) begin
                    run <= 4'd0;                       // dominant
                end else if (run == 4'd10) begin
                    run    <= 4'd0;
                    groups <= groups + 7'd1;
                    if (groups == 7'd127) begin
                        tec        <= 9'd0;
                        rec        <= 8'd0;                // back
                        asked      <= 1'b0;
                        recovering <= 1'b0;
                    end
                end else begin
                    run <= run + 4'd1;
                end
            end
        end else begin
            asked <= 1'b0;
            if (err | ~is_tx)
                owed <= is_tx & no_ack & passive;
            else if (dom_passive)
                owed <= 1'b0;
            if (tx_8)
                tec <= tec + 9'd8;
            else if (ok & is_tx & (tec != 9'd0))                 // rule 7
                tec <= tec - 9'd1;
            // At 128 the node is passive, and more would mean nothing (addendum of 1997, point 4)
            if ((rx_1 | rx_8) & ~rec[7])
                rec <= rec + (rx_8 ? 8'd8 : 8'd1);
            else if (ok & ~is_tx & (rec != 8'd0))                // rule 8
                rec <= rec[7] ? 8'd127 : rec - 8'd1;
        end
    end
endmodule
