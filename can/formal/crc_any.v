// For the proof about can_bsp only: a CRC register that may hold any value in every clock. What is proven with it
// holds for the real one too, and the solver does not have to follow the CRC.
module can_crc15 (input wire clk, input wire clear, input wire en, input wire din, output wire [14:0] crc);
    (* anyseq *) reg [14:0] any;
    assign crc = any;
endmodule
