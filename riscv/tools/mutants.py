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

CORE, REGS, DEC, ALU, CSR = "rv32_core.v", "rv32_regfile.v", "rv32_decode.v", "rv32_alu.v", "rv32_csr.v"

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
    ("JALR with a wrong funct3 runs", DEC, "illegal = (f3 != 3'b000);", "illegal = 1'b0;"),
    ("load with funct3 = 7 runs", DEC, "(f3[2:1] == 2'b11)", "(f3 == 3'b110)"),
    ("SRLI with a bad funct7 runs", DEC, "(f3 == 3'b101 && f7 != 7'b0000000 && f7 != 7'b0100000)", "1'b0"),
    ("FENCE with a wrong funct3 runs", DEC, "illegal = (f3 > 3'b001);", "illegal = 1'b0;"),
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

# Bugs in traps and CSRs, for tools/traps.py and tools/formal.py.
TRAP_MUTANTS = [
    ("mepc is the pc after the trap", CORE, ".trap_pc(ex_pc)", ".trap_pc(ex_pc + 32'd4)"),
    ("trap does not save mepc", CSR, "mepc   <= trap_pc;", ""),
    ("ECALL reports cause 8 (user mode)", CORE, "trap_cause = 4'd11", "trap_cause = 4'd8"),
    ("misaligned store reports a load", CORE, "ex_store ? 4'd6 : 4'd4", "4'd4"),
    ("mtval of an illegal instruction is 0", CORE, "trap_val = ex_insn;", "trap_val = 32'd0;"),
    ("mtval of a misaligned jump is the pc", CORE, "trap_val = target;", "trap_val = ex_pc;"),
    ("trap leaves MIE on", CSR, "mie    <= 1'b0;", ""),
    ("MRET does not restore MIE", CSR, "mie  <= mpie;", ""),
    ("MRET goes to mtvec", CORE, "ex_mret ? mepc", "ex_mret ? mtvec"),
    ("trap goes to mepc", CORE, "trap ? mtvec", "trap ? mepc"),
    ("misaligned jump does not trap", CORE, "bad_target   = jump && target[1]", "bad_target   = 1'b0"),
    ("branch traps although it is not taken", CORE, "bad_target   = jump &&", "bad_target   = (jump || ex_branch) &&"),
    ("unknown CSR reads 0 and does not trap", CSR, "known = event_counter;", ""),
    ("write to a read-only CSR does not trap", CSR, "(!known || (write_req && addr[11:10] == 2'b11))", "!known"),
    ("64-bit store is not illegal", DEC, "illegal = (f3 > 3'b010);", "illegal = (f3 > 3'b011);"),
    ("CSRRC sets the bits", CSR, "(rdata & ~operand)", "(rdata | operand)"),
    ("CSRRWI takes the register, not the number", CORE, "ex_f3[2] ? {27'd0, ex_rs1} : rs1", "rs1"),
    ("mepc keeps its low two bits", CSR, "mepc     <= {wdata[31:2], 2'b00}", "mepc     <= wdata"),
    ("mtvec keeps its low two bits", CSR, "mtvec    <= {wdata[31:2], 2'b00}", "mtvec    <= wdata"),
    ("mstatus.MPP reads 0", CSR, "2'b11, 3'b0, mpie", "2'b00, 3'b0, mpie"),
    ("misa claims a multiplier", CSR, "32'h40000100", "32'h40001100"),
    ("trap is lost during a load-use stall", CORE, ": ex_go && exception;", ": ex_go && !stall && exception;"),
    ("trap saves its state in every clock of a wait", CORE, ".trap(trap), .trap_cause",
     ".trap(ex_valid && (illegal || bad_target || bad_data || bad_access || ex_bad_pc || ex_ecall || ex_ebreak)), .trap_cause"),
    # ---- access faults
    ("load or store outside memory does not trap", CORE, "&& !in_ram && !in_io;", "&& 1'b0;"),
    ("only the store traps outside memory", CORE, "bad_access   = (ex_load || ex_store)", "bad_access   = ex_store"),
    ("RAM seems twice as big", CORE, "target_sum[31:RAM_BITS] == RESET_PC[31:RAM_BITS]",
     "target_sum[31:RAM_BITS+1] == RESET_PC[31:RAM_BITS+1]"),
    ("fetch outside memory does not trap", CORE, "ex_bad_pc  <= id_pc[31:RAM_BITS] != RESET_PC[31:RAM_BITS];",
     "ex_bad_pc  <= 1'b0;"),
    ("store access fault reports a load", CORE, "ex_store ? 4'd7 : 4'd5", "4'd5"),
    ("mtval of a fetch fault is the word", CORE, "trap_cause = 4'd1;  trap_val = ex_pc;", "trap_cause = 4'd1;  trap_val = ex_insn;"),
    ("a word from outside memory reports as illegal", CORE, "if (ex_bad_pc)       begin trap_cause = 4'd1;",
     "if (ex_bad_pc)       begin trap_cause = 4'd2;"),
    # ---- counters
    ("mstatush does not exist", CSR, "12'h310: rdata = 32'd0;", "12'h310: begin rdata = 32'd0; known = 1'b0; end"),
    ("the last event counter does not exist", CSR, "addr[4:0] >= 5'd3;", "addr[4:0] >= 5'd3 && addr[4:0] != 5'd31;"),
    ("address 0xB01 exists", CSR, "addr[4:0] >= 5'd3;", "addr[4:0] >= 5'd1;"),
    ("minstret counts a trapped instruction", CORE, ".retire(ex_go && !trap)", ".retire(ex_go)"),
    ("minstret counts in every clock of a wait", CORE, ".retire(ex_go && !trap)", ".retire(ex_valid && !trap)"),
    ("minstret has 32 bits", CSR, "minstret <= minstret + 64'd1;", "minstret[31:0] <= minstret[31:0] + 32'd1;"),
    ("a write to minstreth is lost", CSR, "minstret[63:32] <= wdata;", ";"),
    ("mcycle has 32 bits", CSR, "mcycle <= mcycle + 64'd1;", "mcycle[31:0] <= mcycle[31:0] + 32'd1;"),
    ("mcycle counts instructions", CSR, "else                                   mcycle <=", "else if (retire)                       mcycle <="),
]
# From the list above, but about traps. The rest of the bugs there is about other things.
TRAP_MUTANTS += [m for m in MUTANTS if m[0] in (
    "trapped load still writes rd", "stall beats a trap", "CSRRS with x0 counts as a write",
    "EX acts again in every clock of a wait")]

# Bugs in the interrupt, for tools/irq.py and tools/formal.py. Only with IRQ = 1. Each is a name and one or more edits.
IRQ_MUTANTS = [
    ("mepc is the pc behind the interrupted one", (CORE, ".trap_pc(ex_pc)", ".trap_pc(irq_on ? ex_pc + 32'd4 : ex_pc)")),
    ("the interrupted store still goes out", (CORE, "ex_valid && !trap && ex_store", "ex_valid && (!trap || (irq_on && !exception)) && ex_store")),
    ("the interrupted load still goes out", (CORE, "ex_valid && !trap && ex_load", "ex_valid && (!trap || (irq_on && !exception)) && ex_load")),
    ("the interrupted instruction still writes rd", (CORE, "ex_valid && !trap && ex_rd_we", "ex_valid && (!trap || irq_on) && ex_rd_we")),
    ("the interrupted CSR write still happens", (CORE, "IRQ != 0 ? csr_access && !irq_on : csr_access", "csr_access"),
     (CSR, "        end else if (do_write) begin\n", "        end\n        if (!rst && !mret && (!trap || irq_on) && do_write) begin\n")),
    ("the interrupted write to minstret or mie happens", (CORE, "IRQ != 0 ? csr_access && !irq_on : csr_access", "csr_access")),
    ("a jump wins over the interrupt", (CORE, "assign redirect_pc = trap ? mtvec", "assign redirect_pc = trap && !(irq_on && jump) ? mtvec")),
    ("an MRET wins over the interrupt: the pc", (CORE, "assign redirect_pc = trap ? mtvec", "assign redirect_pc = trap && !(irq_on && ex_mret) ? mtvec")),
    ("an MRET wins over the interrupt: the CSRs", (CSR, "        end else if (trap) begin\n", "        end else if (trap && !mret) begin\n")),
    ("the instruction behind the interrupted one runs", (CORE, "id_valid && !stall && !redirect;", "id_valid && !stall && !(redirect && !irq_on);")),
    ("mstatus.MIE is ignored", (CSR, "irq_on = irq && mie && meie", "irq_on = irq && meie")),
    ("mie.MEIE is ignored", (CSR, "irq_on = irq && mie && meie", "irq_on = irq && mie")),
    ("switching interrupts off works one clock late", (CSR, "        assign irq_on = irq && mie && meie;\n",
     "        reg late;\n        always @(posedge clk) late <= !rst && !trap && irq && mie && meie;\n        assign irq_on = late;\n")),
    ("an interrupt acts in every clock of a wait", (CORE, "IRQ != 0 ? ex_go && (irq_on || exception)", "IRQ != 0 ? (ex_valid && irq_on) || (ex_go && exception)")),
    ("an interrupt has to wait for a load-use stall", (CORE, ".irq(irq)", ".irq(irq && !stall)")),
    ("mcause has no interrupt bit", (CSR, "{irq_on, 27'd0,", "{1'b0, 27'd0,")),
    ("mcause comes from the interrupted instruction", (CSR, "irq_on ? 4'd11 : trap_cause", "trap_cause")),
    ("mtval comes from the interrupted instruction", (CSR, "irq_on ? 32'd0 : trap_val", "trap_val")),
    ("mip does not show the interrupt", (CSR, "addr[6] ? irq : meie", "addr[6] ? 1'b0 : meie")),
    ("the interrupted instruction counts as retired", (CORE, ".retire(ex_go && !trap)", ".retire(ex_go && (!trap || irq_on))")),
    ("an interrupt leaves interrupts on", (CSR, "            mie    <= 1'b0;\n", "            mie    <= irq_on;\n")),
]


def broken(folder, *bugs):
    """Copy the RTL with these bugs, each (file, old, new), to a folder. Returns the files."""
    texts = {src.name: src.read_text() for src in rv.RTL}
    for file, old, new in bugs:
        assert texts[file].count(old) == 1, f"the text to change must appear once: {old}"
        texts[file] = texts[file].replace(old, new)
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (folder / name).write_text(text)
    return [folder / name for name in texts]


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
        a, b, c, d, example = measure(rv.build_sim(broken(folder, (file, old, new)), folder / "sim"), f".m{i}")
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
