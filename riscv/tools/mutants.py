#!/usr/bin/env python3
"""Plants one bug at a time in a copy of the RTL and records which check notices.

Four checks: the official riscv-tests, the comparison with Spike on random
programs, the timing rule on the same programs, and the comparison with Spike
again with random waits on the memory ports. The first three run with block RAM
timing. A planted bug that no check notices makes this script fail.

usage: mutants.py [number of random programs]
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor

import random_compare
import run_riscv_tests
import rv

CORE, REGS, DEC, ALU = "rv32_core.v", "rv32_regfile.v", "rv32_decode.v", "rv32_alu.v"

# (what is broken, file, original text, text with the bug)
MUTANTS = [
    ("no forwarding from MEM to rs1", CORE, "wire fwd_mem_rs1 = mem_rd_we", "wire fwd_mem_rs1 = 1'b0 && mem_rd_we"),
    ("no forwarding from MEM to rs2", CORE, "wire fwd_mem_rs2 = mem_rd_we", "wire fwd_mem_rs2 = 1'b0 && mem_rd_we"),
    ("no forwarding from WB to rs1", CORE, "wire fwd_wb_rs1  = wb_rd_we", "wire fwd_wb_rs1  = 1'b0 && wb_rd_we"),
    ("no forwarding from WB to rs2", CORE, "wire fwd_wb_rs2  = wb_rd_we", "wire fwd_wb_rs2  = 1'b0 && wb_rd_we"),
    ("WB wins over MEM (older value)", CORE, "fwd_mem_rs1 ? mem_result : fwd_wb_rs1 ? wb_fwd",
     "fwd_wb_rs1 ? wb_fwd : fwd_mem_rs1 ? mem_result"),
    ("x0 is forwarded from MEM", CORE, "mem_rd_we && (mem_rd != 5'd0) && (mem_rd == ex_rs1)",
     "mem_rd_we && (mem_rd == ex_rs1)"),
    ("no register file bypass for rs2", REGS, "wire byp2 = we", "wire byp2 = 1'b0 && we"),
    ("branch compares the old rs2", CORE, "wire cmp_lt  = ($signed(rs1) < $signed(rs2));",
     "wire cmp_lt  = ($signed(rs1) < $signed(ex_rs2_data));"),
    ("no load-use stall", CORE, "wire stall_ex   = ex_valid", "wire stall_ex   = 1'b0 && ex_valid"),
    ("load-use stall ignores rs2", CORE, "(hazard_rs1 || hazard_rs2)", "(hazard_rs1)"),
    ("stall after every load", CORE, "id_valid && (hazard_rs1 || hazard_rs2)", "id_valid"),
    ("stall when the field is not a register", CORE, "wire hazard_rs2 = id_use_rs2 &&", "wire hazard_rs2 ="),
    ("jump does not flush ID", CORE, "id_valid && !stall && !redirect;", "id_valid && !stall;"),
    ("jump does not flush IF", CORE, "if_drop <= redirect;", "if_drop <= 1'b0;"),
    ("FENCE.I does not flush", CORE, "|| ex_mret || ex_fence_i);", "|| ex_mret);"),
    ("predictor: only the direction is checked", CORE, "wire        mispredict = ex_pred_next != next_pc;",
     "wire        mispredict = ex_pred_taken != jump;"),
    ("predictor: not-taken guess is never checked", CORE, "wire        mispredict = ex_pred_next != next_pc;",
     "wire        mispredict = jump && ex_pred_next != next_pc;"),
    ("predictor: a non-jump is never checked", CORE, "wire        mispredict = ex_pred_next != next_pc;",
     "wire        mispredict = ex_ctl && ex_pred_next != next_pc;"),
    ("predictor: recovery always goes to the target", CORE, ": ex_fence_i ? ex_pc + 32'd4 : next_pc;",
     ": ex_fence_i ? ex_pc + 32'd4 : target;"),
    ("predictor: counter does not saturate up", CORE, "if (btb_ctr[ex_idx] != 2'd3) btb_ctr", "btb_ctr"),
    ("predictor: counter never counts down", CORE, "if (btb_ctr[ex_idx] != 2'd0) btb_ctr[ex_idx] <=",
     "if (1'b0) btb_ctr[ex_idx] <="),
    ("predictor: target is not updated", CORE, "                btb_target[ex_idx] <= target[31:2];\n                if",
     "                if"),
    ("predictor: flushed instructions train it", CORE, "PREDICT != 0 && ex_go && !trap && ex_ctl",
     "PREDICT != 0 && !trap && ex_ctl"),
    ("predictor: a wrong entry is not dropped", CORE, "end else if (forget) btb_valid", "end else if (1'b0) btb_valid"),
    ("trapped load still writes rd", CORE, "ex_valid && !trap && ex_rd_we", "ex_valid && ex_rd_we"),
    ("stall beats a trap", CORE, "else if (redirect) pc <= redirect_pc;",
     "else if (redirect && !stall) pc <= redirect_pc;"),
    ("LB is not sign-extended", CORE, "{{24{shifted[7]}}, shifted[7:0]}", "{24'd0, shifted[7:0]}"),
    ("LH extends the sign of bit 7", CORE, "{{16{shifted[15]}}, shifted[15:0]}", "{{16{shifted[7]}}, shifted[15:0]}"),
    ("branch offset is not sign-extended", DEC, "imm_b = {{19{insn[31]}}", "imm_b = {{19{1'b0}}"),
    ("SRA shifts in zeros", ALU, "sa >>> b[4:0]", "a >> b[4:0]"),
    ("SH always writes the low half", CORE, "4'b0011 << mem_result[1:0]", "4'b0011"),
    ("JALR keeps bit 0 of the target", CORE, "target_sum[0] && !ex_jalr", "target_sum[0]"),
    ("CSRRS with x0 counts as a write", CORE, "ex_f3[1:0] == 2'd1 || ex_rs1 != 5'd0", "1'b1"),
    ("misaligned check drops the carry", CORE, "rs1[1:0] + ex_imm[1:0]", "rs1[1:0] ^ ex_imm[1:0]"),
    # ---- the memory handshake
    ("jump forgets a fetch that is still owed", CORE, "if (redirect)    if_drop <= 1'b1;", ""),
    ("pc moves on when the fetch was refused", CORE, "else if (if_taken) pc <=", "else if (imem_req) pc <="),
    ("second fetch while one is owed", CORE, "&& (!if_busy || imem_rvalid)", ""),
    ("no fetch in the clock of an answer", CORE, "(!if_busy || imem_rvalid)", "!if_busy"),
    ("fetch goes on while ID is full", CORE, "!rst && !id_stay &&", "!rst &&"),
    ("instruction is lost while ID waits", CORE, "kept <= id_stay;", "kept <= 1'b0;"),
    ("kept instruction survives a jump", CORE, "if (rst || redirect) kept <=", "if (rst) kept <="),
    ("load does not wait for its answer", CORE, "wait_data = wb_load && !dmem_rvalid", "wait_data = 1'b0"),
    ("refused request counts as taken", CORE, "wait_data || (mem_access && !dmem_ready)", "wait_data"),
    ("access behind a late load is made twice", CORE, "mem_access && !wait_data", "mem_access"),
    ("loaded value is lost while MEM waits", CORE, "wb_result <= wb_data;", ""),
    ("EX acts again in every clock of a wait", CORE, "ex_go = ex_valid && !freeze", "ex_go = ex_valid"),
]


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    tests = run_riscv_tests.build_all()
    with ThreadPoolExecutor(rv.JOBS) as pool:
        programs = list(pool.map(random_compare.make, range(count)))

    def measure(sim, tag):
        failed = run_riscv_tests.failures(sim, tests, tag)
        with ThreadPoolExecutor(rv.JOBS) as pool:
            results = list(pool.map(lambda p: random_compare.judge(sim, *p, tag)[:2], programs))
            slow = list(pool.map(lambda n: random_compare.judge(
                sim, *programs[n], tag, random_compare.wait_percent(n), n + 1)[0], range(count)))
        values, waits = [w for w, _ in results if w], [w for w in slow if w]
        return (len(failed), len(values), sum(bool(t) for _, t in results), len(waits),
                (values + waits or [""])[0])

    clean = measure(rv.build_sim(), ".clean")
    assert clean[:4] == (0, 0, 0, 0), f"the original design must pass first: {clean}"

    rows, missed = [], 0
    print(f"{'planted bug':42}{'riscv-tests':>12}{'Spike':>8}{'timing':>8}{'waits':>8}")
    for i, (name, file, old, new) in enumerate(MUTANTS):
        folder = rv.BUILD / f"mutants/{i}"
        folder.mkdir(parents=True, exist_ok=True)
        rtl = []
        for src in rv.RTL:
            text = src.read_text()
            if src.name == file:
                assert text.count(old) == 1, f"{name}: the text to change must appear once"
                text = text.replace(old, new)
            (folder / src.name).write_text(text)
            rtl.append(folder / src.name)
        a, b, c, d, example = measure(rv.build_sim(rtl, folder / "sim"), f".m{i}")
        rows.append({"name": name, "riscv_tests": a, "spike": b, "timing": c, "waits": d, "example": example})
        missed += not (a or b or c or d)
        print(f"{name:42}{a:>9}/{len(tests)}{b:>5}/{count}{c:>5}/{count}{d:>5}/{count}", flush=True)
    (rv.BUILD / "mutants.json").write_text(json.dumps(
        {"tests": len(tests), "programs": count, "rows": rows}, indent=1))
    by = {k: sum(bool(r[k]) for r in rows) for k in ("riscv_tests", "spike", "timing", "waits")}
    print(f"planted bugs caught: {len(rows) - missed} of {len(rows)} (riscv-tests {by['riscv_tests']}, "
          f"Spike comparison {by['spike']}, timing rule {by['timing']}, with waits {by['waits']})")
    sys.exit(bool(missed))


if __name__ == "__main__":
    main()
