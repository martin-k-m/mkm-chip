// Functional coverage: counts how often each hazard case really happened.
// It only watches signals inside the core. COVER prints "COV <name> <count>"
// at the end. NEVER is the opposite: a case that must stay at zero.
// Both look only at clocks in which the pipeline moves (`go`), so a wait does
// not count one instruction many times. COVER_ANY and NEVER_ANY look at every
// clock; they are for the memory handshake.
`define COVER(name, cond) \
    integer name = 0; \
    always @(posedge clk) if (!rst && go && (cond)) name = name + 1; \
    final $display(`"COV name %0d`", name);
`define NEVER(name, cond) \
    integer name = 0; \
    always @(posedge clk) if (!rst && go && (cond)) name = name + 1; \
    final $display(`"NEVER name %0d`", name);

`define COVER_ANY(name, cond) \
    integer name = 0; \
    always @(posedge clk) if (!rst && (cond)) name = name + 1; \
    final $display(`"COV name %0d`", name);
`define NEVER_ANY(name, cond) \
    integer name = 0; \
    always @(posedge clk) if (!rst && (cond)) name = name + 1; \
    final $display(`"NEVER name %0d`", name);

module coverage (input wire clk, input wire rst);
    wire go = !tb_core.dut.freeze;

    // ---- what is in EX --------------------------------------------------
    reg u1, u2;                                    // EX really reads rs1 / rs2
    always @(posedge clk) if (go) begin u1 <= tb_core.dut.id_use_rs1; u2 <= tb_core.dut.id_use_rs2; end

    wire ex      = tb_core.dut.ex_valid;
    wire e_br    = ex && tb_core.dut.ex_branch;
    wire e_ld    = ex && tb_core.dut.ex_load;
    wire e_st    = ex && tb_core.dut.ex_store;
    wire e_jalr  = ex && tb_core.dut.ex_jalr;
    wire e_csr   = ex && tb_core.dut.ex_csr;
    wire e_alu   = ex && !e_br && !e_ld && !e_st && !e_jalr && !e_csr;
    wire [4:0] rs1 = tb_core.dut.ex_rs1;
    wire [4:0] rs2 = tb_core.dut.ex_rs2;

    // ---- where EX gets its two registers from ---------------------------
    wire m1 = u1 && tb_core.dut.fwd_mem_rs1;
    wire m2 = u2 && tb_core.dut.fwd_mem_rs2;
    wire w1 = u1 && tb_core.dut.fwd_wb_rs1 && !tb_core.dut.fwd_mem_rs1;
    wire w2 = u2 && tb_core.dut.fwd_wb_rs2 && !tb_core.dut.fwd_mem_rs2;
    // The register file bypass is used in ID, so remember it for one clock.
    reg b1, b2;
    always @(posedge clk) if (go) begin
        b1 <= tb_core.dut.id_use_rs1 && tb_core.dut.regfile.byp1 && tb_core.dut.id_rs1 != 0;
        b2 <= tb_core.dut.id_use_rs2 && tb_core.dut.regfile.byp2 && tb_core.dut.id_rs2 != 0;
    end
    wire i1 = b1 && !m1 && !w1;
    wire i2 = b2 && !m2 && !w2;

    `COVER(fwd_mem_rs1_alu,        e_alu  && m1)
    `COVER(fwd_mem_rs1_branch,     e_br   && m1)
    `COVER(fwd_mem_rs1_load_addr,  e_ld   && m1)
    `COVER(fwd_mem_rs1_store_addr, e_st   && m1)
    `COVER(fwd_mem_rs1_jalr,       e_jalr && m1)
    `COVER(fwd_mem_rs1_csr,        e_csr  && m1)
    `COVER(fwd_mem_rs2_alu,        e_alu  && m2)
    `COVER(fwd_mem_rs2_branch,     e_br   && m2)
    `COVER(fwd_mem_rs2_store_data, e_st   && m2)
    `COVER(fwd_wb_rs1_alu,         e_alu  && w1)
    `COVER(fwd_wb_rs1_branch,      e_br   && w1)
    `COVER(fwd_wb_rs1_load_addr,   e_ld   && w1)
    `COVER(fwd_wb_rs1_store_addr,  e_st   && w1)
    `COVER(fwd_wb_rs1_jalr,        e_jalr && w1)
    `COVER(fwd_wb_rs1_csr,         e_csr  && w1)
    `COVER(fwd_wb_rs2_alu,         e_alu  && w2)
    `COVER(fwd_wb_rs2_branch,      e_br   && w2)
    `COVER(fwd_wb_rs2_store_data,  e_st   && w2)
    `COVER(bypass_rs1_alu,         e_alu  && i1)
    `COVER(bypass_rs1_branch,      e_br   && i1)
    `COVER(bypass_rs1_load_addr,   e_ld   && i1)
    `COVER(bypass_rs1_store_addr,  e_st   && i1)
    `COVER(bypass_rs1_jalr,        e_jalr && i1)
    `COVER(bypass_rs1_csr,         e_csr  && i1)
    `COVER(bypass_rs2_alu,         e_alu  && i2)
    `COVER(bypass_rs2_branch,      e_br   && i2)
    `COVER(bypass_rs2_store_data,  e_st   && i2)

    // ---- what kind of instruction made the forwarded value --------------
    function is_link(input [6:0] op); is_link = (op == 7'h6f || op == 7'h67); endfunction
    wire [6:0] mop = tb_core.dut.mem_insn[6:0];
    wire [6:0] wop = tb_core.dut.t_insn[6:0];
    wire use_m = ex && (m1 || m2);
    wire use_w = ex && (w1 || w2);
    `COVER(from_mem_alu,  use_m && !is_link(mop) && mop != 7'h73)
    `COVER(from_mem_csr,  use_m && mop == 7'h73)
    `COVER(from_wb_alu,   use_w && !is_link(wop) && wop != 7'h73 && wop != 7'h03)
    `COVER(from_wb_csr,   use_w && wop == 7'h73)
    `COVER(from_wb_load,  use_w && wop == 7'h03)
    reg b_link;                                    // a return address (JAL, JALR)
    always @(posedge clk) if (go) b_link <= is_link(wop);
    `COVER(from_bypass_link, ex && (i1 || i2) && b_link)

    `COVER(from_mem_link, use_m && is_link(mop))   // possible once a jump is predicted
    `COVER(from_wb_link,  use_w && is_link(wop))

    // ---- the branch predictor -------------------------------------------
    wire pt   = tb_core.dut.ex_pred_taken;
    wire mis  = tb_core.dut.mispredict && !tb_core.dut.trap;
    wire tkn  = tb_core.dut.jump;
    wire ctl  = tb_core.dut.ex_ctl;
    `COVER(predicted_branch_right,     e_br && pt && !mis)
    `COVER(predicted_branch_not_taken, e_br && pt && !tkn)
    `COVER(unpredicted_branch_taken,   e_br && !pt && tkn)
    `COVER(predicted_jal_right,        ex && tb_core.dut.ex_jal && pt && !mis)
    `COVER(predicted_jalr_right,       e_jalr && pt && !mis)
    `COVER(predicted_jalr_wrong_target, e_jalr && pt && mis)
    `COVER(predicted_a_non_jump,       ex && pt && !ctl)
    `COVER(entry_replaced,             tb_core.dut.train && tkn && !tb_core.dut.ex_hit &&
                                       tb_core.dut.btb_valid[tb_core.dut.ex_idx])

    // ---- corner cases of forwarding -------------------------------------
    `COVER(both_match_rs1_newer_wins, ex && m1 && tb_core.dut.fwd_wb_rs1)
    `COVER(both_match_rs2_newer_wins, ex && m2 && tb_core.dut.fwd_wb_rs2)
    `COVER(rs1_from_mem_rs2_from_wb,  ex && m1 && w2)
    `COVER(rs1_from_wb_rs2_from_mem,  ex && w1 && m2)
    `COVER(rs1_and_rs2_same_from_mem, ex && m1 && m2)
    `COVER(x0_written_in_mem_not_forwarded,
           ex && u1 && rs1 == 0 && tb_core.dut.mem_rd_we && tb_core.dut.mem_rd == 0 && tb_core.dut.mem_result != 0)
    `COVER(x0_written_in_wb_not_forwarded,
           ex && u1 && rs1 == 0 && tb_core.dut.wb_rd_we && tb_core.dut.wb_rd == 0 && tb_core.dut.wb_data != 0)

    // ---- load-use stall --------------------------------------------------
    wire st = tb_core.dut.stall && !tb_core.dut.redirect;
    wire h1 = tb_core.dut.hazard_rs1;
    wire h2 = tb_core.dut.hazard_rs2;
    wire id = tb_core.dut.id_valid;
    `COVER(stall_rs1_only,    st && h1 && !h2)
    `COVER(stall_rs2_only,    st && !h1 && h2)
    `COVER(stall_rs1_and_rs2, st && h1 && h2)
    `COVER(stall_load_in_mem, st && tb_core.dut.stall_mem)   // only with LOAD_USE = 2
    `COVER(stall_for_alu,        st && !tb_core.dut.id_branch && !tb_core.dut.id_load && !tb_core.dut.id_store
                                    && !tb_core.dut.id_jalr && !tb_core.dut.id_csr)
    `COVER(stall_for_branch,     st && tb_core.dut.id_branch)
    `COVER(stall_for_load_addr,  st && tb_core.dut.id_load)
    `COVER(stall_for_store_addr, st && tb_core.dut.id_store && h1)
    `COVER(stall_for_store_data, st && tb_core.dut.id_store && h2)
    `COVER(stall_for_jalr,       st && tb_core.dut.id_jalr)
    `COVER(stall_for_csr,        st && tb_core.dut.id_csr)
    `COVER(no_stall_field_matches_but_unused, e_ld && id && !h1 && !h2 && tb_core.dut.ex_rd != 0 &&
           (tb_core.dut.id_rs1 == tb_core.dut.ex_rd || tb_core.dut.id_rs2 == tb_core.dut.ex_rd))
    `COVER(no_stall_load_to_x0, e_ld && id && tb_core.dut.ex_rd == 0 && (h1 || h2))
    `COVER(stall_and_trap_together, tb_core.dut.stall && tb_core.dut.trap)

    // ---- flushes ---------------------------------------------------------
    wire rd = tb_core.dut.redirect;
    wire tr = tb_core.dut.trap;
    wire [2:0] f3 = tb_core.dut.ex_f3;
    wire tk = tb_core.dut.jump;
    `COVER(flush_branch,  rd && !tr && e_br)
    `COVER(flush_jal,     rd && !tr && ex && tb_core.dut.ex_jal)
    `COVER(flush_jalr,    rd && !tr && e_jalr)
    `COVER(flush_trap,    rd && tr)
    `COVER(flush_mret,    rd && !tr && ex && tb_core.dut.ex_mret)
    `COVER(flush_fence_i, rd && !tr && ex && tb_core.dut.ex_fence_i)
    `COVER(flush_kills_load,      rd && id && tb_core.dut.id_load)
    `COVER(flush_kills_store,     rd && id && tb_core.dut.id_store)
    `COVER(flush_kills_reg_write, rd && id && tb_core.dut.id_rd_we)
    `COVER(flush_kills_jump,      rd && id && (tb_core.dut.id_jal || tb_core.dut.id_jalr))
    `COVER(flush_kills_illegal,   rd && id && tb_core.dut.id_illegal)
    reg [2:0] since;                               // clocks since the last redirect
    always @(posedge clk) since <= rst ? 3'd7 : rd ? 3'd0 : (since == 3'd7) ? 3'd7 : since + 3'd1;
    `COVER(jump_lands_on_a_jump,  rd && since == 3'd2)
    `COVER(fence_i_right_behind_store, ex && tb_core.dut.ex_fence_i && tb_core.dut.mem_store)

    `COVER(beq_taken,  e_br && f3 == 0 && tk)   `COVER(beq_not_taken,  e_br && f3 == 0 && !tk)
    `COVER(bne_taken,  e_br && f3 == 1 && tk)   `COVER(bne_not_taken,  e_br && f3 == 1 && !tk)
    `COVER(blt_taken,  e_br && f3 == 4 && tk)   `COVER(blt_not_taken,  e_br && f3 == 4 && !tk)
    `COVER(bge_taken,  e_br && f3 == 5 && tk)   `COVER(bge_not_taken,  e_br && f3 == 5 && !tk)
    `COVER(bltu_taken, e_br && f3 == 6 && tk)   `COVER(bltu_not_taken, e_br && f3 == 6 && !tk)
    `COVER(bgeu_taken, e_br && f3 == 7 && tk)   `COVER(bgeu_not_taken, e_br && f3 == 7 && !tk)

    // ---- traps -----------------------------------------------------------
    wire [3:0] cause = tb_core.dut.trap_cause;
    `COVER(trap_misaligned_jump,  tr && cause == 0)
    `COVER(trap_illegal,          tr && cause == 2)
    `COVER(trap_ebreak,           tr && cause == 3)
    `COVER(trap_misaligned_load,  tr && cause == 4)
    `COVER(trap_misaligned_store, tr && cause == 6)
    `COVER(trap_ecall,            tr && cause == 11)
    `COVER(trap_fetch_fault,      tr && cause == 1)
    `COVER(trap_load_fault,       tr && cause == 5)
    `COVER(trap_store_fault,      tr && cause == 7)

    // ---- every load and store in every byte lane --------------------------
    // Stores are seen in MEM, loads in WB, where their data arrives.
    wire       ml = tb_core.dut.wb_load;
    wire [2:0] lf = tb_core.dut.wb_f3;
    wire [1:0] ll = tb_core.dut.wb_result[1:0];
    wire       ms = tb_core.dut.mem_store;
    wire [2:0] mf = tb_core.dut.mem_f3;
    wire [1:0] lane = tb_core.dut.mem_result[1:0];
    wire       neg = tb_core.dut.load_data[31];
    `COVER(lb_lane0,  ml && lf == 0 && ll == 0)  `COVER(lb_lane1,  ml && lf == 0 && ll == 1)
    `COVER(lb_lane2,  ml && lf == 0 && ll == 2)  `COVER(lb_lane3,  ml && lf == 0 && ll == 3)
    `COVER(lbu_lane0, ml && lf == 4 && ll == 0)  `COVER(lbu_lane1, ml && lf == 4 && ll == 1)
    `COVER(lbu_lane2, ml && lf == 4 && ll == 2)  `COVER(lbu_lane3, ml && lf == 4 && ll == 3)
    `COVER(lh_lane0,  ml && lf == 1 && ll == 0)  `COVER(lh_lane2,  ml && lf == 1 && ll == 2)
    `COVER(lhu_lane0, ml && lf == 5 && ll == 0)  `COVER(lhu_lane2, ml && lf == 5 && ll == 2)
    `COVER(lw_word,   ml && lf == 2)
    `COVER(lb_negative, ml && lf == 0 && neg)      `COVER(lh_negative, ml && lf == 1 && neg)
    `COVER(sb_lane0,  ms && mf == 0 && lane == 0)  `COVER(sb_lane1,  ms && mf == 0 && lane == 1)
    `COVER(sb_lane2,  ms && mf == 0 && lane == 2)  `COVER(sb_lane3,  ms && mf == 0 && lane == 3)
    `COVER(sh_lane0,  ms && mf == 1 && lane == 0)  `COVER(sh_lane2,  ms && mf == 1 && lane == 2)
    `COVER(sw_word,   ms && mf == 2)

    // ---- the memory handshake ---------------------------------------------
    wire if_owed = tb_core.dut.if_busy && !tb_core.imem_rvalid;   // no answer yet
    wire refused_i = tb_core.imem_req && !tb_core.imem_ready;
    wire refused_d = tb_core.dmem_req && !tb_core.dmem_ready;
    wire wdata = tb_core.dut.wait_data;
    wire frz   = tb_core.dut.freeze;
    `COVER_ANY(predicted_fetch_refused,      refused_i && tb_core.dut.pred_taken)
    `COVER_ANY(guess_changes_while_refused,  refused_i && tb_core.dut.train && tb_core.dut.ex_idx == tb_core.dut.if_idx)
    `COVER_ANY(training_waits_for_memory,    frz && ctl)
    `COVER_ANY(fetch_refused,                refused_i)
    `COVER_ANY(fetch_answer_late,            if_owed)
    `COVER_ANY(jump_while_fetch_is_owed,     rd && !tr && if_owed)
    `COVER_ANY(trap_while_fetch_is_owed,     tr && if_owed)
    `COVER_ANY(jump_in_the_clock_of_answer,  rd && tb_core.dut.if_busy && tb_core.imem_rvalid)
    `COVER_ANY(jump_while_fetch_is_refused,  rd && refused_i)
    `COVER_ANY(jump_in_the_clock_of_request, rd && tb_core.dut.if_taken)
    `COVER_ANY(old_fetch_dropped,            tb_core.imem_rvalid && tb_core.dut.if_drop)
    `COVER_ANY(jump_throws_away_kept,        rd && tb_core.dut.kept)
    `COVER_ANY(kept_for_two_clocks,          tb_core.dut.kept && tb_core.dut.id_stay)
    `COVER_ANY(load_refused,                 refused_d && tb_core.dut.mem_load)
    `COVER_ANY(store_refused,                refused_d && tb_core.dut.mem_store)
    `COVER_ANY(load_answer_late,             wdata)
    `COVER_ANY(load_late_and_access_behind,  wdata && tb_core.dut.mem_access)
    `COVER_ANY(answer_kept_while_mem_waits,  frz && !wdata && ml)
    `COVER_ANY(jump_waits_for_memory,        frz && ex && tb_core.dut.jump)
    `COVER_ANY(csr_waits_for_memory,         frz && e_csr)
    `COVER_ANY(ecall_waits_for_memory,       frz && ex && tb_core.dut.ex_ecall)
    `COVER_ANY(mret_waits_for_memory,        frz && ex && tb_core.dut.ex_mret)
    `COVER_ANY(fence_i_waits_for_store,      frz && ex && tb_core.dut.ex_fence_i && tb_core.dut.mem_store)
    `COVER_ANY(wait_during_load_use,         frz && tb_core.dut.stall)
    `COVER_ANY(fetch_arrives_while_frozen,   frz && tb_core.imem_rvalid && !tb_core.dut.if_drop)

    // The rules of the port: one unanswered read, and never an answer lost.
    `NEVER_ANY(fetch_while_one_is_owed,  tb_core.imem_req && if_owed)
    `NEVER_ANY(access_while_one_is_owed, tb_core.dmem_req && wdata)
    `NEVER_ANY(fetch_while_id_is_full,   tb_core.imem_req && tb_core.dut.id_stay)
    // Nothing can jump until the first instruction after the last jump is there.
    `NEVER_ANY(second_jump_while_dropping, rd && if_owed && tb_core.dut.if_drop)
    `NEVER_ANY(unknown_handshake,        ^{tb_core.imem_req, tb_core.dmem_req, frz} === 1'bx)

    // ---- must never happen -----------------------------------------------
    `NEVER(forward_from_load_in_mem, ex && (m1 || m2) && tb_core.dut.mem_load)
    `NEVER(load_redirects_without_trap_or_guess, tb_core.dut.stall_ex && rd && !tr && !pt)
    `NEVER(store_in_a_trapped_instruction, tb_core.dut.mem_trap && (ms || tb_core.dut.mem_rd_we))
endmodule
