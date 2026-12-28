// Formal properties of rtl/uart_rx.v: every byte of a sender whose baud rate is off is
// received, once, with the right value and no framing error. tools/uart_rx_formal.py puts
// this text inside a scratch copy of the module, just before `endmodule`. The design file
// has no formal code in it. CLKS_PER_BIT, BIT_MIN and BIT_MAX are set by the script.
//
// The sender in part 1 is a model. It keeps every bit on the line for BIT_MIN to BIT_MAX
// receiver clocks, and the solver picks the length of each bit on its own. It also picks
// the bytes and the pauses between frames, with no pause at all as one choice.

    localparam integer BIT_MIN = `BIT_MIN;
    localparam integer BIT_MAX = `BIT_MAX;
    // the clock of the sender's frame in which the receiver takes its last sample
    localparam integer LAST_LOOK = HALF_WAIT + 9 * CLKS_PER_BIT;

    reg f_past = 0;                      // 0 in the first clock only, which is the reset
    always @(posedge clk) f_past <= 1;
    always @* assume (rst == !f_past);

    // ---- 1. The sender ----------------------------------------------------------------
    // slot: 0 idle, 1 start bit, 2 to 9 data bits (LSB first), 10 stop bit
    (* anyseq *) wire       any_go;      // start a frame in the next clock
    (* anyseq *) wire       any_end;     // end this bit after this clock
    (* anyseq *) wire [7:0] any_byte;

    reg [3:0]  s_slot = 0;
    reg [15:0] s_age  = 0;               // clocks this bit has been on the line, from 1
    reg [15:0] s_t    = 0;               // clocks since the frame began, from 0
    reg [7:0]  s_byte = 0;

    function line_of(input [3:0] slot, input [7:0] b);
        line_of = (slot == 1) ? 1'b0 : (slot >= 2 && slot <= 9) ? b[slot - 4'd2] : 1'b1;
    endfunction

    wire bit_over = s_slot != 0 && s_age >= BIT_MIN && (any_end || s_age >= BIT_MAX);
    wire starts   = f_past && any_go && (s_slot == 0 || (s_slot == 10 && bit_over));

    always @(posedge clk) begin
        if (starts) begin
            s_slot <= 1;
            s_age  <= 1;
            s_t    <= 0;
            s_byte <= any_byte;
        end else if (s_slot != 0) begin
            s_t <= s_t + 1;
            if (bit_over) begin
                s_slot <= (s_slot == 10) ? 4'd0 : s_slot + 4'd1;
                s_age  <= 1;
            end else
                s_age <= s_age + 1;
        end
    end
    always @* assume (rx == line_of(s_slot, s_byte));
`ifdef NO_PAUSE
    // Only for the searches for a counterexample or a cover: a new frame starts as soon as one can. It
    // only removes traces, so what is found with it is also a trace without it.
    always @* assume (any_go);
`endif
`ifdef SHORT_LONG
    // Only for the covers, for the same reason: start, d1, d3, d5, d7 are as short as
    // allowed, the other bits as long as allowed.
    always @* assume (any_end == s_slot[0]);
`endif

    // ---- 2. The sender as the receiver sees it: two clocks later ------------------------
    // sync1 is the line two clocks ago, so these are the sender's registers two clocks ago.
    reg [3:0]  m_slot = 0,  v_slot = 0;
    reg [15:0] m_age  = 0,  v_age  = 0;
    reg [15:0] m_t    = 0,  v_t    = 0;
    reg [7:0]  m_byte = 0,  v_byte = 0;
    always @(posedge clk) begin
        {m_slot, m_age, m_t, m_byte} <= {s_slot, s_age, s_t, s_byte};
        {v_slot, v_age, v_t, v_byte} <= {m_slot, m_age, m_t, m_byte};
    end

    // A byte is due one clock after the last sample
    reg       due = 0;
    reg [7:0] due_byte = 0;
    always @(posedge clk) begin
        due <= f_past && v_slot != 0 && v_t == LAST_LOOK;
        if (v_slot != 0 && v_t == LAST_LOOK) due_byte <= v_byte;
    end

    // ---- 3. The properties --------------------------------------------------------------
    always @(posedge clk) if (f_past) begin
        one_byte_per_frame: assert (valid == due);
        no_frame_error:     assert (!frame_err);
        if (valid) right_byte: assert (data == due_byte);
    end

    // ---- 4. Covers -----------------------------------------------------------------------
    reg       saw_short = 0, saw_long = 0;      // a shortest and a longest bit, in one frame
    reg       both = 0;                          // the frame being received had both
    reg [1:0] got = 0;
    reg       followed = 0;                      // this frame came with no pause before it
    always @(posedge clk) begin
        if (starts) {saw_short, saw_long} <= 0;
        else if (bit_over) begin
            if (s_age == BIT_MIN) saw_short <= 1;
            if (s_age == BIT_MAX) saw_long  <= 1;
        end
        if (starts) followed <= s_slot == 10;
        if (v_slot != 0 && v_t == LAST_LOOK) both <= saw_short && saw_long;
        if (valid && got != 3) got <= got + 1;
    end
    always @(posedge clk) if (f_past) begin
        short_and_long_bits: cover (valid && both);
        back_to_back:        cover (valid && got == 1 && followed);
    end

    // ---- 5. Helper facts, only for the induction proof -------------------------------------
    // Induction starts from any state, also ones that cannot happen. These facts rule those
    // out. They are asserted, not assumed, so they are proved together with the rest.
`ifdef HELPERS
    // a sender state that can exist
    function sender_ok(input [3:0] slot, input [15:0] age, input [15:0] t);
        sender_ok = slot <= 10 && (slot == 0 || (age >= 1 && age <= BIT_MAX
                    && t >= (slot - 1) * BIT_MIN + age - 1 && t <= (slot - 1) * BIT_MAX + age - 1));
    endfunction
    // state b can be one clock after state a
    function follows(input [3:0] a_slot, input [15:0] a_age, input [15:0] a_t, input [7:0] a_byte,
                     input [3:0] b_slot, input [15:0] b_age, input [15:0] b_t, input [7:0] b_byte);
        reg over;
        begin
            over = a_slot != 0 && a_age >= BIT_MIN;
            if (b_slot == 1 && b_t == 0)
                follows = b_age == 1 && (a_slot == 0 || (a_slot == 10 && over));
            else if (b_slot == 0)
                follows = a_slot == 0 || (a_slot == 10 && over);
            else
                follows = a_slot != 0 && b_t == a_t + 1 && b_byte == a_byte
                          && ((b_slot == a_slot && b_age == a_age + 1 && a_age < BIT_MAX)
                              || (over && b_slot == a_slot + 1 && b_age == 1));
        end
    endfunction

    wire [15:0] n = bit_idx;                                   // data bits read so far
    wire [7:0]  read_mask = (9'd1 << bit_idx) - 9'd1;
    always @(posedge clk) if (f_past) begin
        h_sender: assert (sender_ok(s_slot, s_age, s_t) && sender_ok(m_slot, m_age, m_t)
                          && sender_ok(v_slot, v_age, v_t));
        h_order:  assert (follows(v_slot, v_age, v_t, v_byte, m_slot, m_age, m_t, m_byte)
                          && follows(m_slot, m_age, m_t, m_byte, s_slot, s_age, s_t, s_byte));
        h_sync:   assert (sync0 == line_of(m_slot, m_byte) && sync1 == line_of(v_slot, v_byte));
        h_low:    assert (!low_stop);
        // the receiver's state follows from the time in the frame
        if (v_slot == 0 || v_t == 0 || v_t > LAST_LOOK) begin
            h_idle:  assert (state == S_IDLE && bit_idx == 0);
            if (v_slot != 0 && v_t == 0) h_armed: assert (left == HALF_WAIT - 1 || !f_past);
        end else if (v_t <= HALF_WAIT)
            h_start: assert (state == S_START && bit_idx == 0 && v_t + left == HALF_WAIT);
        else if (v_t <= HALF_WAIT + 8 * CLKS_PER_BIT) begin
            h_data:  assert (state == S_DATA && left < CLKS_PER_BIT
                             && v_t + left == HALF_WAIT + (n + 1) * CLKS_PER_BIT);
            h_shift: assert ((shift >> (4'd8 - bit_idx)) == (v_byte & read_mask));
        end else
            h_stop:  assert (state == S_STOP && left < CLKS_PER_BIT && v_t + left == LAST_LOOK
                             && bit_idx == 0 && shift == v_byte);
        // the frame is still on the line when the receiver takes its last sample
        if (v_slot != 0 && v_t == LAST_LOOK) h_stop_bit: assert (v_slot == 10);
    end
`endif
