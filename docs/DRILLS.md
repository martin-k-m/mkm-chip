# Drills: five small changes to make by hand

Each drill has a branch (`drill/1-...` to `drill/5-...`) that adds **one failing test** to the testbench and changes nothing else. Your job: change the RTL until that test passes and the others still do. Do it by hand, read the waveform (`make wave`), and be able to say why it was wrong.

Rules for each drill:

1. `git switch drill/N-...` and run `make sim`. It fails on the new test only.
2. Fix it in `rtl/`. Do not edit the testbench to make the test pass.
3. Run `make sim` (all four bit widths) and `make mutation`. Both must still be green.
4. Say out loud, in one sentence, what was wrong and what the fix changed.

The branches are not merged on purpose. The reference fixes are at the bottom (spoilers). They were checked in the same way: the new test fails alone on the current RTL, and passes with the fix at all four bit widths.

| # | Branch | What it checks |
|---|---|---|
| 1 | `drill/1-break-gives-one-error` | A line stuck low (a break) gives one framing error, not one every 10 bit times |
| 2 | `drill/2-ready-low-in-reset` | `ready` must be low while reset is held |
| 3 | `drill/3-back-to-back-exact-period` | Frames sent back to back are exactly 10 bit times apart |
| 4 | `drill/4-one-clock-glitch-is-outvoted` | A one-clock glitch inside a data bit must not flip the bit |
| 5 | `drill/5-line-low-during-reset` | A line that is low when reset ends is not a start bit |

## Drill 1: A line stuck low (a break) gives one framing error, not one every 10 bit times

- **New test:** `tb/tb_uart.v`: `test_break_gives_one_error`
- **Why it fails now:** After a framing error the receiver goes straight back to IDLE, sees the line still low, and starts another frame. A real receiver waits for the line to go high again.
- **Done when:** A break (line low for 50 bit times) must give no byte and exactly one framing error. Before the change it gives about five errors.
- **Say it:** one sentence on what was wrong. This is how real UARTs detect a break: one error, then silence until the line is idle.

## Drill 2: `ready` must be low while reset is held

- **New test:** `tb/tb_uart.v`: `test_ready_low_in_reset`
- **Why it fails now:** `ready` is `state == S_IDLE`, and the state is IDLE during reset, so the transmitter says it is ready while it cannot take anything (the reset wins).
- **Done when:** `ready` reads 0 while `rst` is high and 1 two clocks after it is released.
- **Say it:** one sentence on what was wrong. A one-line change, but it shows why a handshake needs a defined behaviour in reset. Note the existing reset test had to wait a clock before looking at `ready`: reading a signal in the same time step as the change that drives it is a testbench race.

## Drill 3: Frames sent back to back are exactly 10 bit times apart

- **New test:** `tb/tb_uart.v`: `test_back_to_back_exact_period`
- **Why it fails now:** `ready` rises at the end of the stop bit and the next byte is taken one clock later, so a stream is 10 bit times plus one clock per byte. That is 0.1 % slow at 100 clocks per bit and 6 % at 16.
- **Done when:** The time between two consecutive takes (`ready` falling) is exactly `10 * CPB` clocks.
- **Say it:** one sentence on what was wrong. This is the kind of thing that decides whether a streaming transmitter keeps up with a receiver that runs at the nominal rate.

## Drill 4: A one-clock glitch inside a data bit must not flip the bit

- **New test:** `tb/tb_uart.v`: `drive_frame_glitch` and `test_glitch_is_outvoted`
- **Why it fails now:** The receiver takes one sample per bit. A glitch that covers that one clock flips the bit. The test moves a one-clock low glitch across bit 3 of an all-ones frame: one of the 14 positions (at CPB 16) gives a wrong byte.
- **Done when:** A one-clock glitch at any position inside a data bit gives the right byte (CPB at least 4).
- **Say it:** one sentence on what was wrong. The usual 16x oversampling UART does the same with 3 of 16 samples. Majority voting trades a little tolerance asymmetry for noise immunity.

## Drill 5: A line that is low when reset ends is not a start bit

- **New test:** `tb/tb_uart.v`: `test_line_low_during_reset`
- **Why it fails now:** After reset the receiver is in IDLE with its synchronizer showing high, then it sees the low line and takes it for a start bit. The line goes high after three bit times, and the receiver delivers a byte (0xFC) that nobody sent.
- **Done when:** A line held low through the reset and for three bit times after it, then released, gives no byte and no error.
- **Say it:** one sentence on what was wrong. Think of a cable plugged in after power-up, or a transmitter that is still in reset itself.

## Answers (spoilers)

The reference changes, as diffs against the current `main`. Not committed anywhere.

### Drill 1

Add a fifth state `S_WAIT`. On a framing error go there. In `S_WAIT`, go to IDLE when the (synchronized) line is high. The state register needs 3 bits.

```diff
--- a/rtl/uart_rx.v
+++ b/rtl/uart_rx.v
@@ -23,11 +23,11 @@
     output reg        frame_err
 );
     localparam integer CW = (CLKS_PER_BIT > 2) ? $clog2(CLKS_PER_BIT) : 1;   // width of the bit counter
-    localparam [1:0] S_IDLE = 2'd0, S_START = 2'd1, S_DATA = 2'd2, S_STOP = 2'd3;
+    localparam [2:0] S_IDLE = 3'd0, S_START = 3'd1, S_DATA = 3'd2, S_STOP = 3'd3, S_WAIT = 3'd4;
     localparam integer HALF_WAIT = CLKS_PER_BIT / 2;   // clocks to wait in S_START
 
     reg        sync0, sync1;
-    reg [1:0]  state;
+    reg [2:0]  state;
     reg [CW-1:0] count;
     reg [2:0]  bit_idx;
     reg [7:0]  shift;
@@ -90,11 +90,15 @@
                             valid <= 1'b1;
                         end else begin
                             frame_err <= 1'b1;
+                            state     <= S_WAIT;   // wait for the line to go high again
                         end
                     end else begin
                         count <= count + {{(CW-1){1'b0}},1'b1};
                     end
                 end
+                S_WAIT: begin
+                    if (sync1) state <= S_IDLE;
+                end
                 default: state <= S_IDLE;
             endcase
         end
```

### Drill 2

`assign ready = (state == S_IDLE) && !rst;`

```diff
--- a/rtl/uart_tx.v
+++ b/rtl/uart_tx.v
@@ -26,7 +26,7 @@
     reg [2:0]  bit_idx;
     reg [7:0]  shift;
 
-    assign ready = (state == S_IDLE);
+    assign ready = (state == S_IDLE) && !rst;
 
     always @(posedge clk) begin
         if (rst) begin
```

### Drill 3

Make `ready` high on the last clock of the stop bit as well, and in that clock, if `valid` is high, load the next byte and go straight to START.

```diff
--- a/rtl/uart_tx.v
+++ b/rtl/uart_tx.v
@@ -26,7 +26,7 @@
     reg [2:0]  bit_idx;
     reg [7:0]  shift;
 
-    assign ready = (state == S_IDLE);
+    assign ready = (state == S_IDLE) || (state == S_STOP && count == CLKS_PER_BIT - 1);
 
     always @(posedge clk) begin
         if (rst) begin
@@ -73,7 +73,13 @@
                 S_STOP: begin
                     if (count == CLKS_PER_BIT - 1) begin
                         count <= {CW{1'b0}};
-                        state <= S_IDLE;
+                        if (valid) begin           // take the next byte on the last clock of the stop bit
+                            shift <= data;
+                            tx    <= 1'b0;
+                            state <= S_START;
+                        end else begin
+                            state <= S_IDLE;
+                        end
                     end else begin
                         count <= count + {{(CW-1){1'b0}},1'b1};
                     end
```

### Drill 4

Take three samples one clock apart at the end of the bit time and let the majority decide (two flip-flop bits of vote). The decision moves one clock earlier, so the tolerance range moves a little (93 to 100 % at 16 clocks per bit in the run below).

```diff
--- a/rtl/uart_rx.v
+++ b/rtl/uart_rx.v
@@ -31,6 +31,8 @@
     reg [CW-1:0] count;
     reg [2:0]  bit_idx;
     reg [7:0]  shift;
+    reg [1:0]  vote;                    // samples that were high, out of the first two
+    wire [2:0] total = {1'b0, vote} + {2'b0, sync1};
 
     always @(posedge clk) begin
         if (rst) begin
@@ -69,9 +71,12 @@
                     end
                 end
                 S_DATA: begin
+                    // three samples, one clock apart, ending at the last clock of the bit: majority wins
+                    if (count == CLKS_PER_BIT - 3)      vote <= {1'b0, sync1};
+                    else if (count == CLKS_PER_BIT - 2) vote <= vote + {1'b0, sync1};
                     if (count == CLKS_PER_BIT - 1) begin
                         count         <= {CW{1'b0}};
-                        shift[bit_idx] <= sync1;
+                        shift[bit_idx] <= (total >= 3'd2);
                         if (bit_idx == 3'd7) begin
                             state <= S_STOP;
                         end else begin
```

### Drill 5

Needs the same wait state as drill 1 (do drill 1 first, or add the state here). Reset into `S_WAIT`, and reset the synchronizer flops to 0 so the wait cannot end before a real high has been seen.

```diff
--- a/rtl/uart_rx.v
+++ b/rtl/uart_rx.v
@@ -23,20 +23,20 @@
     output reg        frame_err
 );
     localparam integer CW = (CLKS_PER_BIT > 2) ? $clog2(CLKS_PER_BIT) : 1;   // width of the bit counter
-    localparam [1:0] S_IDLE = 2'd0, S_START = 2'd1, S_DATA = 2'd2, S_STOP = 2'd3;
+    localparam [2:0] S_IDLE = 3'd0, S_START = 3'd1, S_DATA = 3'd2, S_STOP = 3'd3, S_WAIT = 3'd4;
     localparam integer HALF_WAIT = CLKS_PER_BIT / 2;   // clocks to wait in S_START
 
     reg        sync0, sync1;
-    reg [1:0]  state;
+    reg [2:0]  state;
     reg [CW-1:0] count;
     reg [2:0]  bit_idx;
     reg [7:0]  shift;
 
     always @(posedge clk) begin
         if (rst) begin
-            sync0     <= 1'b1;
-            sync1     <= 1'b1;
-            state     <= S_IDLE;
+            sync0     <= 1'b0;   // not a real level: forces the wait for a real high
+            sync1     <= 1'b0;
+            state     <= S_WAIT;
             count     <= {CW{1'b0}};
             bit_idx   <= 3'd0;
             shift     <= 8'd0;
@@ -90,11 +90,15 @@
                             valid <= 1'b1;
                         end else begin
                             frame_err <= 1'b1;
+                            state     <= S_WAIT;   // wait for the line to go high again
                         end
                     end else begin
                         count <= count + {{(CW-1){1'b0}},1'b1};
                     end
                 end
+                S_WAIT: begin
+                    if (sync1) state <= S_IDLE;
+                end
                 default: state <= S_IDLE;
             endcase
         end
```

Results with the reference fixes, 22 Dec 2026, `make sim` at 4, 8, 16 and 100 clocks per bit: drills 1, 2, 3 and 5 pass at all four. Drill 4 passes at all four; the tolerance range printed at 16 clocks per bit moves from 100 to 106 % to 93 to 100 %, because the decision is taken one clock earlier. `make mutation` was not re-run on the fixed versions.
