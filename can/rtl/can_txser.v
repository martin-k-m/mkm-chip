// can_txser: turns the frame in the buffer into bits, from the first id bit to the last CRC bit,
// stuff bits included. After that it gives recessive bits. It knows nothing about the bus.
//
// `load` comes when the start bit was read, and `next` when a bit that this node sent was read.
// `bit_out` is the bit to send after that. The start bit itself is not sent from here: it
// is always dominant, it is the first of the run that stuffing counts, and a 0 leaves the
// cleared CRC register at 0.
//
// After five equal bits the opposite bit is sent, and it counts as the first bit of the next
// run. If the last CRC bit ends a run of five, one stuff bit still follows.
//
// The frame is not shifted out. A counter picks the bits, so the buffer still holds the
// frame when the node has to send it again.
module can_txser (
    input  wire        clk,
    input  wire        rst,
    input  wire        load,
    input  wire        next,
    input  wire [28:0] id,          // standard frame: bits 10 to 0
    input  wire        ext,
    input  wire        rtr,
    input  wire [3:0]  dlc,
    input  wire [63:0] data,        // byte 0 (sent first) in bits 7 to 0
    output wire        bit_out
);
    localparam [1:0] F_HEADER = 2'd0, F_DATA = 2'd1, F_CRC = 2'd2, F_END = 2'd3;

    reg [1:0] field;
    reg [5:0] count;       // F_DATA: bits sent. Other fields: bits left, minus 1
    reg       last;        // the bit before this one
    reg [2:0] run;         // how many equal bits in a row

    // standard: id, RTR, IDE, r0, length code
    // extended: id (11), SRR, IDE, id (18), RTR, r1, r0, length code
    wire [37:0] header = ext ? {id[28:18], 1'b1, 1'b1, id[17:0], rtr, 1'b0, 1'b0, dlc}
                             : {20'd0, id[10:0], rtr, 1'b0, 1'b0, dlc};
    wire [14:0] crc;
    wire has_data        = ~rtr & (dlc != 4'd0);
    wire [2:0] last_byte = dlc[3] ? 3'd7 : dlc[2:0] - 3'd1;
    wire stuff           = (run == 3'd5);
    wire raw             = (field == F_HEADER) ? header[count] :
                           (field == F_DATA)   ? data[{count[5:3], ~count[2:0]}] :
                           (field == F_CRC)    ? crc[14] : 1'b1;

    assign bit_out = stuff ? ~last : raw;

    can_crc15 u_crc (.clk(clk), .clear(load), .en(next & ~stuff & (field != F_END)), .din(raw), .crc(crc));

    always @(posedge clk) begin
        if (rst) begin
            field <= F_END;
            count <= 6'd0;
            last  <= 1'b1;
            run   <= 3'd0;
        end else if (load) begin
            field <= F_HEADER;
            count <= ext ? 6'd37 : 6'd17;
            last  <= 1'b0;
            run   <= 3'd1;
        end else if (next & stuff) begin
            last  <= ~last;
            run   <= 3'd1;
        end else if (next & (field != F_END)) begin
            last  <= raw;
            run   <= (raw == last) ? run + 3'd1 : 3'd1;
            count <= (field == F_DATA) ? count + 6'd1 : count - 6'd1;
            case (field)
                F_HEADER: if (count == 6'd0) begin
                    field <= has_data ? F_DATA : F_CRC;
                    count <= has_data ? 6'd0 : 6'd14;
                end
                F_DATA: if (count == {last_byte, 3'd7}) begin
                    field <= F_CRC;
                    count <= 6'd14;
                end
                default: if (count == 6'd0) field <= F_END;
            endcase
        end
    end
endmodule
