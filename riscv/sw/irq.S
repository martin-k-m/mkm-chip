# The program that tools/irq.py interrupts at every clock. It has the cases in which an instruction
# could run twice, not at all, or half: loads with a user right behind them, stores, swaps of a CSR,
# jumps, traps, FENCE.I, and places where interrupts are off. It looks at nothing itself. The tool
# compares every instruction, the registers and the memory with a run without an interrupt.
#   sp  stack, only for the handler        gp  counts passed places
    .section .text.init
    .globl _start
    .option norelax
_start:
    la   sp, stack_top
    la   t0, handler
    csrw mtvec, t0
    li   t0, 0x800
    csrw mie, t0                    # MEIE
    li   t0, 0x88                   # MPIE too. It is 1 after every MRET, so reading mstatus later
    csrw mstatus, t0                # gives the same with and without an interrupt
    li   gp, 0
    la   a0, data

    # ---- load, use at once, store back
    li   s0, 3
1:  lw   t0, 0(a0)
    addi t0, t0, 1
    sw   t0, 0(a0)
    lw   t1, 0(a0)
    add  t2, t1, t1
    lw   t3, 4(a0)
    lw   t4, 8(a0)
    sub  t5, t3, t4
    sb   t5, 13(a0)
    lh   t6, 12(a0)
    sh   t6, 14(a0)
    addi s0, s0, -1
    bnez s0, 1b                     # taken twice: the predictor learns it and is wrong at the end
    addi gp, gp, 1

    # ---- a swap is visible if it happens twice
    li   s1, 0x1234
    csrw mscratch, s1
    li   s2, 0x5678
    csrrw s2, mscratch, s2
    csrrw s2, mscratch, s2
    csrrw s2, mscratch, s2
    csrrs s3, mscratch, s2
    csrrc s4, mscratch, s3
    csrrwi s5, mscratch, 7
    lw   s6, 4(a0)
    csrrw s6, mscratch, s6          # the operand comes from the load before it
    csrr s7, mscratch
    addi gp, gp, 1

    # ---- calls. The return goes to another place each time
    jal  ra, function
    jal  ra, function
    la   t0, function
    jalr ra, 0(t0)
    addi gp, gp, 1

    # ---- traps: nothing of the instruction may happen, and the handler runs once
    li   s8, 55
    ecall
    lw   s8, 1(a0)                  # misaligned
    add  s9, s8, s8
    sw   s8, 2(a0)                  # misaligned
    .word 0                         # illegal
    ebreak
    lw   s8, 16(a0)                 # an address without memory
    lw   s8, 0(s8)
    beq  x0, x0, 2f + 2             # a misaligned target
    nop
2:  addi gp, gp, 1

    # ---- interrupts off, then on again
    csrci mstatus, 8
    lw   t0, 0(a0)
    addi t0, t0, 1
    sw   t0, 0(a0)
    ecall                           # MRET must leave them off
    lw   t0, 0(a0)
    addi t0, t0, 1
    sw   t0, 0(a0)
    csrsi mstatus, 8
    addi gp, gp, 1
    li   t1, 0x800                  # the same with the other switch
    csrrc t5, mie, t1               # done twice, it would read 0
    lw   t0, 0(a0)
    addi t0, t0, 1
    sw   t0, 0(a0)
    csrs mie, t1
    csrr t2, mie
    csrr t3, mstatus

    # ---- MRET as a jump. mepc belongs to the handler, so interrupts must be off
    csrci mstatus, 8
    la   t0, 3f
    csrw mepc, t0
    mret                            # turns them on, because MPIE is 1
    addi gp, gp, 100
3:  addi gp, gp, 1

    # ---- the same with interrupts on. An interrupt before the MRET is done writes its own mepc over ours.
    # So the handler goes back to the first of these lines, and the program starts them again
mret_first:
    la   t0, 7f
    csrw mepc, t0
mret_last:
    mret
    addi gp, gp, 100
7:  addi gp, gp, 1

    # ---- code that changes itself
    la   t0, 4f
    lw   t1, 20(a0)
    sw   t1, 0(t0)
    fence.i
4:  addi gp, gp, 100                # becomes addi gp, gp, 1
    fence

    # ---- stores and loads in a row, then a loop of stores
    sw   gp, 24(a0)
    sw   s2, 28(a0)
    sw   s3, 32(a0)
    lw   t0, 24(a0)
    lw   t1, 28(a0)
    lw   t2, 32(a0)
    li   s0, 4
    addi t3, a0, 40
5:  sw   s0, 0(t3)
    addi t3, t3, 4
    addi s0, s0, -1
    bnez s0, 5b
    csrr t4, minstret               # the tool counts itself, handler included
    li   t4, 0

    csrci mstatus, 8                # the last chance was before this line
    la   t0, tohost
    li   t1, 1
    sw   t1, 0(t0)
6:  j    6b

function:
    add  t1, ra, gp
    lw   t2, 0(a0)
    xor  t1, t1, t2
    jr   ra

    # ---- one handler for both. It uses the stack, so the program may use every other register
    .align 2
    .globl handler
handler:
    addi sp, sp, -8
    sw   t0, 0(sp)
    sw   t1, 4(sp)
    csrr t0, mcause
    bltz t0, interrupt
    la   t0, traps                  # a trap: count it and go on behind the instruction
    lw   t1, 0(t0)
    addi t1, t1, 1
    sw   t1, 0(t0)
    csrr t0, mepc
    addi t0, t0, 4
    csrw mepc, t0
    j    leave
interrupt:                          # the tool looks at what these read
    csrr t0, mepc
    la   t1, mret_first
    bltu t0, t1, 8f
    la   t1, mret_last
    bltu t1, t0, 8f
    la   t0, mret_first
    csrw mepc, t0
8:
    csrr t0, mtval
    csrr t0, mstatus
    csrr t0, mip
    la   t0, irq_ack
    sw   x0, 0(t0)                  # the line goes down
leave:
    lw   t0, 0(sp)
    lw   t1, 4(sp)
    addi sp, sp, 8
    mret

    .data
    .align 4
    .globl data, data_end, irq_ack
data:
    .word 10, 0x89abcdef, 0x01234567, 0
    .word 0x40000000, 0x00118193    # an address without memory; addi gp, gp, 1
    .fill 10, 4, 0
traps:
    .word 0
data_end:
    .align 4
irq_ack:                            # behind data_end: only an interrupt writes here
    .word 0
stack:
    .fill 8, 4, 0
stack_top:
    .section .tohost, "aw", @progbits
    .globl tohost, fromhost
    .align 6
tohost:   .dword 0
fromhost: .dword 0
