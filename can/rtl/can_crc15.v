// can_crc15: the CAN CRC, one bit at a time.
//
// Polynomial x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1 (0x4599 without the top
// bit), start value 0. Two properties save hardware elsewhere:
//   feed the register its own top bit -> it only shifts, so the transmitter reads
//                                        the CRC out of bit 14
//   feed it a frame and then its CRC  -> it ends at 0 if the CRC was right, so the
//                                        receiver needs no second register
module can_crc15 (
    input  wire        clk,
    input  wire        clear,   // wins over en
    input  wire        en,
    input  wire        din,
    output reg  [14:0] crc
);
    always @(posedge clk) begin
        if (clear)
            crc <= 15'd0;
        else if (en)
            crc <= {crc[13:0], 1'b0} ^ ((crc[14] ^ din) ? 15'h4599 : 15'h0000);
    end
endmodule
