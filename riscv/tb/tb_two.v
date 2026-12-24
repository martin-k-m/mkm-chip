// Two small computers (fpga/soc_can.v) with the same program on one simulated CAN wire. It plays the
// person at the serial ports and can disturb the bus. It judges nothing: tools/soc_can.py does.
//
//   A <text>, B <text>      a line that computer sent over its serial port
//   LEDS                    of both, at the end
//   SEEN ...                what the CAN nodes went through, only without -DGATES
//
//   +letters=abc  sent to one computer, one after the other. The next one goes out when the line for
//   +asker=1      the last one came back. asker=1: to computer B
//   +flip=N       one bit in about N is read wrong, by A, by B or by both. +seed=S.
//   +calm=MS      no more wrong bits after so many ms
//   +cut=N        after N frames A can no longer pull the wire low, until 200 us after it is bus-off
//   +twice=N      in frame N after the start A reads the last bit wrong, so that B gets that frame twice
//   +down=0 or 1  A or B is held in reset, from the start or +after=N frames, for +ms=MS
//   +wire=FILE    every change of the wire: time in ns, level
//   +limit=MS     give up after so many ms
`timescale 1ns/1ps
module tb_two;
    parameter TEXT = "", DATA = "";
    localparam real UART = 1.0e9 / 115200.0, BIT = 2000.0;

    // Two crystals are never the same. B is 0.3 % slower. A real pair is 100 times closer.
    reg clk_a = 0, clk_b = 0;
    always #41.667 clk_a = ~clk_a;
    initial #13.7 forever #41.792 clk_b = ~clk_b;

    reg  [1:0] line_in = 2'b11;
    wire [1:0] line_out, green_n, red_n, tx;
    reg  [1:0] flip = 2'b00;
    reg        cut = 0;
    reg  [1:0] button = 2'b11;
    // 100 ns from a node to the wire and 100 ns back: transceivers, and some metres of cable.
    wire       wire_a, wire_b, seen;
    assign #100 wire_a = tx[0] | cut;
    assign #100 wire_b = tx[1];
    wire       bus = wire_a & wire_b;
    assign #100 seen = bus;

`ifdef GATES
    soc_can a (
`else
    soc_can #(.PROGRAM(TEXT), .CONSTANTS(DATA)) a (
`endif
        .clk(clk_a), .btn_n(button[0]), .uart_rx(line_in[0]), .uart_tx(line_out[0]),
        .ledg_n(green_n[0]), .ledr_n(red_n[0]), .can_rx(seen ^ flip[0]), .can_tx(tx[0]));
`ifdef GATES
    soc_can b (
`else
    soc_can #(.PROGRAM(TEXT), .CONSTANTS(DATA)) b (
`endif
        .clk(clk_b), .btn_n(button[1]), .uart_rx(line_in[1]), .uart_tx(line_out[1]),
        .ledg_n(green_n[1]), .ledr_n(red_n[1]), .can_rx(seen ^ flip[1]), .can_tx(tx[1]));

    // ---- the serial ports ----------------------------------------------------
    integer lines [0:1];
    genvar g;
    generate for (g = 0; g < 2; g = g + 1) begin : port
        reg [8*100-1:0] text = 0;
        reg [7:0]       c;
        integer         i;
        initial begin
            lines[g] = 0;
            #5000 forever begin
                @(negedge line_out[g]);
                #(UART / 2);
                for (i = 0; i < 8; i = i + 1) #(UART) c[i] = line_out[g];
                #(UART) if (line_out[g] !== 1'b1) $display("BAD stop bit");
                if (c == "\n") begin
                    $display("%s %0s", g ? "B" : "A", text);
                    text = 0; lines[g] = lines[g] + 1;
                end else text = {text[8*99-1:0], c >= " " && c <= "~" ? c : 8'h3f};    // "?" for junk
            end
        end
    end endgenerate

    integer asker = 0, k, n, limit = 1000;
    reg [8*8-1:0] letters = 0;
    reg [7:0]     letter;
    initial begin
        if ($value$plusargs("asker=%d", asker)) ;
        if ($value$plusargs("limit=%d", limit)) ;
        if ($value$plusargs("letters=%s", letters)) ;
        // Both said that they are ready, or the one that is down from the start cannot.
        wait ((lines[0] > 0 || (down == 0 && after == 0)) && (lines[1] > 0 || (down == 1 && after == 0)));
        for (n = 7; n >= 0; n = n - 1) begin
            letter = letters[8*n +: 8];
            if (letter != 0) begin
                line_in[asker] = 0; #(UART);
                for (k = 0; k < 8; k = k + 1) begin line_in[asker] = letter[k]; #(UART); end
                line_in[asker] = 1;
                @(lines[asker]);
                #(UART * 12);
            end
        end
        #3_000_000;                                  // the other side may still be writing
        finish_now;
    end
    initial begin #1 repeat (limit) #1_000_000; $display("TIMEOUT"); finish_now; end

    task finish_now;
        begin
            $display("LEDS A green=%b red=%b B green=%b red=%b", !green_n[0], !red_n[0], !green_n[1], !red_n[1]);
`ifndef GATES
            $display("SEEN frames=%0d errors=%0d bus-off=%0d flips=%0d fullest=%0d", frames, errors, offs, flips, fullest);
`endif
            $finish;
        end
    endtask

    integer down = 2, after = 0, down_ms = 1000;
    initial if ($value$plusargs("down=%d", down)) begin
        if ($value$plusargs("after=%d", after)) ;
        if ($value$plusargs("ms=%d", down_ms)) ;
`ifndef GATES
        wait (frames >= after);
`endif
        button[down] = 0;
        repeat (down_ms) #1_000_000;
        button[down] = 1;
    end

    // ---- the wire --------------------------------------------------------------
    reg [8*200-1:0] name;
    integer file = 0;
    initial if ($value$plusargs("wire=%s", name)) file = $fopen(name, "w");
    always @(bus) if (file != 0) $fdisplay(file, "%0.0f %b", $realtime, bus);

    integer every = 0, seed = 1, flips = 0, calm = 1000;
    reg [1:0] who;
    initial if ($value$plusargs("flip=%d", every)) begin
        if ($value$plusargs("seed=%d", seed)) seed = seed * 32'd2654435761;   // near seeds give near numbers
        if ($value$plusargs("calm=%d", calm)) ;
        wait (lines[0] > 0 && lines[1] > 0);
        while ($realtime < calm * 1.0e6) begin
            #(BIT * ($unsigned($random(seed)) % (2 * every)) + $unsigned($random(seed)) % 2000);
            who = 1 + $unsigned($random(seed)) % 3;
            flip = who; #(BIT) flip = 2'b00;
            flips = flips + 1;
        end
    end

`ifndef GATES
    // ---- a look inside, to disturb at the right moment and to count ------------
    integer frames = 0, errors = 0, offs = 0, fullest = 0, cut_at = 0, twice_at = 0;
    wire [4:0] waiting_a = a.can.head - a.can.tail, waiting_b = b.can.head - b.can.tail;
    always @(posedge a.can.rx_valid or posedge b.can.rx_valid) frames = frames + 1;
    always @(posedge a.can.tx_err or posedge b.can.tx_err) errors = errors + 1;
    always @(posedge a.can.bus_off or posedge b.can.bus_off) offs = offs + 1;
    always @(waiting_a) if (waiting_a > fullest) fullest = waiting_a;
    always @(waiting_b) if (waiting_b > fullest) fullest = waiting_b;
    initial if ($value$plusargs("cut=%d", cut_at)) begin
        wait (frames == cut_at);
        #30_000 cut = 1;
        @(posedge a.can.bus_off) #200_000 cut = 0;
    end
    initial if ($value$plusargs("twice=%d", twice_at)) begin
        wait (frames == twice_at);                   // B took it at the last but one bit
        #500 flip[0] = 1; #(BIT) flip[0] = 0;        // and A reads the last one wrong
    end
`endif
endmodule
