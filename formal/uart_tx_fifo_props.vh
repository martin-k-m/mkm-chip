// Formal properties of rtl/uart_tx_fifo.v: a byte goes in on sys_clk, crosses the FIFO and
// leaves on the `tx` pin. tools/uart_fifo_formal.py puts this text inside a scratch copy of
// the module, just before `endmodule`. The design files have no formal code in them.
//
// formal/async_fifo_props.vh is put into the FIFO inside, so its clock model, wire model,
// reset rules and properties are here too. The names f_... are wires that the script brings
// out of the FIFO, and u_... are registers of the transmitter. The reference in part 1 and
// the monitor in part 2 use only the ports of the design (f_pick is a free choice of the
// solver, not a signal of the design).

    (* gclk *) reg gclk;
    localparam [AW+1:0] DEPTH = 1 << AW;

    // ---- 1. What went in ---------------------------------------------------------
    // The rule in the header of the design: taken on an edge where valid and ready are 1.
    // There is no `!sys_rst` here on purpose. If ready were 1 in reset, a byte would count
    // as taken and then be lost.
    reg  [AW+1:0] taken = 0;                        // number of bytes taken so far
    reg           followed = 0;                     // the solver picks one byte to follow
    reg  [AW+1:0] its_number;
    reg  [7:0]    its_value;
    always @(posedge sys_clk) if (valid && ready) begin
        taken <= taken + 1;
        if (f_pick && !followed) begin
            followed   <= 1;
            its_number <= taken;
            its_value  <= data;
        end
    end

    // ---- 2. What came out: a monitor on the pin -------------------------------------
    // It looks at `tx` on every uart_clk edge. The first 0 on an idle line starts a frame.
    // A frame is 10 bits of CLKS_PER_BIT samples each: 0, eight data bits, 1.
    reg           in_frame = 0;
    reg  [3:0]    m_bit = 0;                        // 0 start, 1 to 8 data, 9 stop
    reg  [7:0]    m_count = 0;                      // samples seen in this bit
    reg  [7:0]    m_byte = 0;
    reg  [AW+1:0] sent = 0;                         // number of whole frames
    reg           its_out = 0;                      // the followed byte has been sent
    reg  [2:0]    idle_wait = 0;                    // edges on an idle line with a byte waiting

    wire [AW+1:0] waiting = taken - sent;           // taken, but its frame is not finished
    wire          bit_ends   = (m_count == CLKS_PER_BIT - 1);
    wire          frame_ends = in_frame && m_bit == 9 && bit_ends;
    wire          its_frame  = followed && !its_out && sent == its_number;
    // the bit this sample belongs to. An idle line that goes to 0 is sample 0 of a start bit
    wire          sampling = !uart_rst && (in_frame || !tx);
    always @(posedge uart_clk) if (!uart_rst) begin
        if (sampling) begin
            in_frame <= !frame_ends;
            m_count  <= bit_ends ? 8'd0 : m_count + 8'd1;
            if (bit_ends) m_bit <= (m_bit == 9) ? 4'd0 : m_bit + 4'd1;
            if (m_bit >= 1 && m_bit <= 8 && m_count == 0) m_byte[m_bit - 1] <= tx;
            if (frame_ends) begin
                sent <= sent + 1;
                if (its_frame) its_out <= 1;
            end
        end
        idle_wait <= (!in_frame && tx && waiting != 0 && f_w_arrived) ? idle_wait + 1 : 0;
    end

    // ---- 3. The properties ------------------------------------------------------------
    always @(posedge uart_clk) if (sampling) begin
        if (m_bit == 0) start_bit_low:  assert (!tx);
        if (m_bit == 9) stop_bit_high:  assert (tx);
        if (m_bit >= 1 && m_bit <= 8 && m_count != 0)
                        data_bit_steady: assert (tx == m_byte[m_bit - 1]);
        // a frame never starts unless a byte was taken for it
        nothing_extra:  assert (waiting != 0);
        // the frame with the number of the followed byte carries its value
        if (frame_ends && its_frame) right_byte: assert (m_byte == its_value);
    end
    always @(posedge gclk) begin
        ready_low_in_reset: assert (!(sys_rst && ready));
        // DEPTH bytes in the FIFO and one in the transmitter. More means one was lost.
        room_for_all:       assert (waiting <= DEPTH + 1);
        // The line does not stay idle while a byte waits. The count starts again while the
        // write pointer is still on the wire (f_w_arrived), as in the FIFO's own properties.
        line_not_stuck:     assert (idle_wait <= 4);
    end

    // ---- 4. Covers ----------------------------------------------------------------------
    // SCHEDULE fixes most free choices, so that the solver finds these long traces quickly.
    // It only removes traces: one found with it is also a trace without it.
    // Both clocks tick on every second step, the sender offers OFFERED bytes at once.
    // With FREE_SENDER it offers what it likes, for the self-test of the covers.
`ifdef SCHEDULE
`ifndef OFFERED
`define OFFERED 2 * DEPTH
`endif
    localparam integer OFFERED = `OFFERED;
    reg phase = 0;
    always @(posedge gclk) phase <= !phase;
    always @* begin
        assume (sys_clk == phase && uart_clk == phase);
        assume (sys_rst == !f_ready && uart_rst == !f_ready);
`ifndef FREE_SENDER
        assume (valid == (taken < OFFERED));
`endif
        assume (data == {taken, 4'h5});
    end
`endif
    reg was_refused = 0, back_to_back = 0, ended1 = 0, ended2 = 0;
    always @(posedge sys_clk) if (f_ready && valid && !ready && !sys_rst) was_refused <= 1;
    always @(posedge uart_clk) if (!uart_rst) begin
        ended1 <= frame_ends;
        ended2 <= ended1;
        if (!in_frame && !tx && ended2) back_to_back <= 1;   // one idle sample between frames
    end
    always @(posedge gclk) if (f_ready) begin
        byte_refused:       cover (was_refused);
        design_holds_max:   cover (waiting == DEPTH + 1);
        followed_byte_sent: cover (its_out);
        next_frame_follows: cover (back_to_back);
        // 2 * DEPTH bytes: both pointers went through all their values
        pointers_wrap:      cover (sent == 2 * DEPTH && waiting == 0 && !in_frame);
    end

    // ---- 5. Helper facts, only for the induction proof -------------------------------------
    // Induction starts from any state, also ones the design can never be in. These facts rule
    // those out. They are asserted, not assumed, so they are proved together with the rest.
`ifdef HELPERS
    localparam [1:0] IDLE = 0, START = 1, DATA = 2, STOP = 3;
    wire sending = (u_state != IDLE);
    // the data bits that the monitor has read already, as a mask
    wire [4:0] seen_bits = (u_state == STOP) ? 5'd8 : (u_state == DATA) ? u_bit + (u_count != 0) : 5'd0;
    wire [7:0] seen      = (9'd1 << seen_bits) - 9'd1;
    always @(posedge gclk) begin
        // the reference here and the one inside the FIFO are the same
        t_same: assert (taken == f_words_in && followed == f_followed);
        if (followed) t_same_byte: assert (its_number == f_its_number && its_value == f_its_value);
        if (f_r_edges == 0 || !f_r_run)
            t_not_started: assert (!in_frame && m_bit == 0 && m_count == 0 && sent == 0 && !its_out && idle_wait == 0);
        if (f_r_edges != 0) begin
            if (!f_r_run) t_reset: assert (u_state == IDLE);
            t_count: assert (u_count < CLKS_PER_BIT && sent == f_words_out - sending);
            // the monitor is in the same place of the frame as the transmitter
            t_place: assert (in_frame == (sending && !(u_state == START && u_count == 0))
                             && m_count == (sending ? u_count : 0)
                             && m_bit == (u_state == DATA ? 4'd1 + u_bit : u_state == STOP ? 4'd9 : 4'd0));
            t_line:  assert (tx == (u_state == DATA ? u_shift[u_bit] : u_state != START));
            t_seen:  assert (((m_byte ^ u_shift) & seen) == 0);
            // where the followed byte is: in the FIFO, in the transmitter, or sent
            if (its_out) t_out: assert (followed && f_came_out);
            if (f_came_out && !its_out)
                t_in_transmitter: assert (sending && its_number == sent && u_shift == its_value);
            if (followed && !its_out) t_ahead: assert (its_number - sent < waiting);
            t_wait: assert (sending ? idle_wait <= 4 && (idle_wait == 0 || (u_state == START && u_count == 0))
                                    : idle_wait <= 3 && (!f_empty || idle_wait <= f_empty_wait));
        end
    end
`endif
