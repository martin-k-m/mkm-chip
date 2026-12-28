// Step 1: a counter on the LEDs. It proves the tools, the flashing and the clock.
// With the 12 MHz clock and LOW = 22: the green LED changes every 2^21 clocks
// (0.175 s), the five Pmod LEDs count up once every 2^22 clocks (0.35 s).
`default_nettype none
module top_blink #(
    parameter integer LOW = 22
) (
    input  wire       clk,
    input  wire       btn_n,          // held down: the counter stays at 0
    output wire       ledg_n,         // lit at 0
    output wire       ledr_n,         // lit at 0: on while the button is pressed
    output wire [4:0] led,            // lit at 1
    output wire [1:0] probe           // [0] clk / 12 = 1 MHz, [1] green LED signal
);
    reg [1:0] btn = 2'b11;
    reg [LOW+4:0] count = 0;
    reg [2:0] six = 0;
    reg       mhz = 0;
    always @(posedge clk) begin
        btn <= {btn[0], btn_n};
        count <= btn[1] ? count + 1'b1 : {(LOW+5){1'b0}};
        // a square wave of 6 clocks high, 6 low
        six <= (six == 3'd5) ? 3'd0 : six + 3'd1;
        if (six == 3'd5) mhz <= !mhz;
    end
    assign led    = count[LOW+4:LOW];
    assign ledg_n = ~count[LOW-1];
    assign ledr_n = btn[1];
    assign probe  = {count[LOW-1], mhz};
endmodule
