// Every probe has one assertion that MUST fail and prints FIRED, and, where it makes
// sense, one that must hold and prints FALSE if it does not. A tool that skips the
// assertion prints neither, and that is how run_probes.py finds out.
// yosys has no `else` part on assertions. It reports the label (must_fail, must_hold).
// iverilog has no labels on asserts inside a clocked block, so only yosys sees those.
`ifdef YOSYS
  `define MUST_FAIL must_fail:
  `define MUST_HOLD must_hold:
  `define FIRED
  `define FALSE
`else
  `define MUST_FAIL
  `define MUST_HOLD
  `define FIRED else $display("FIRED")
  `define FALSE else $display("FALSE")
`endif
// a counter: 0, 1, 2, ... one step per clock
`define COUNTER reg [7:0] n = 0; always @(posedge clk) n <= n + 8'd1;
