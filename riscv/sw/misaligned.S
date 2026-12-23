# Misaligned loads and stores, done in software.
#
# The core traps on a load or store that is not on its natural boundary, which
# the ISA allows. This handler then does the access one byte at a time and
# returns, so the program never notices. The official test ma_data needs it.
# The riscv-tests trap vector jumps to mtvec_handler if a program defines it,
# and has already overwritten t5 and t6 (x30, x31) by then.

    .text
    .globl mtvec_handler
mtvec_handler:
    la   t5, frame                  # save every register, so that the register
    .irp r, 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
    sw   x\r, 4*\r(t5)              # number in the instruction is an index
    .endr

    csrr s0, mepc
    lw   s1, 0(s0)                  # s1 = the instruction that trapped
    addi s0, s0, 4
    csrw mepc, s0                   # return to the one after it
    csrr s2, mtval                  # s2 = the misaligned address
    srli s3, s1, 12
    andi s3, s3, 7                  # s3 = funct3: 1 lh, 2 lw, 5 lhu, 1 sh, 2 sw
    csrr t0, mcause
    li   t1, 4
    beq  t0, t1, load
    li   t1, 6
    beq  t0, t1, store
    li   t0, 1337                   # any other trap: report a failure
    la   t1, tohost
1:  sw   t0, 0(t1)
    j    1b

load:
    lbu  t0, 0(s2)
    lbu  t1, 1(s2)
    slli t1, t1, 8
    or   t0, t0, t1                 # t0 = the low halfword
    li   t2, 2
    beq  s3, t2, load_word
    li   t2, 5
    beq  s3, t2, load_done          # lhu: already zero-extended
    slli t0, t0, 16                 # lh: copy bit 15 upwards
    srai t0, t0, 16
    j    load_done
load_word:
    lbu  t1, 2(s2)
    slli t1, t1, 16
    or   t0, t0, t1
    lbu  t1, 3(s2)
    slli t1, t1, 24
    or   t0, t0, t1
load_done:
    srli t1, s1, 7                  # rd, times 4
    andi t1, t1, 31
    slli t1, t1, 2
    add  t1, t1, t5
    sw   t0, 0(t1)                  # restored into rd below
    j    done

store:
    srli t1, s1, 20                 # rs2, times 4
    andi t1, t1, 31
    slli t1, t1, 2
    add  t1, t1, t5
    lw   t0, 0(t1)
    sb   t0, 0(s2)
    srli t0, t0, 8
    sb   t0, 1(s2)
    li   t2, 2
    bne  s3, t2, done
    srli t0, t0, 8
    sb   t0, 2(s2)
    srli t0, t0, 8
    sb   t0, 3(s2)

done:
    .irp r, 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,31,30
    lw   x\r, 4*\r(t5)              # x30 is t5, so it goes last
    .endr
    mret

    .bss
    .align 2
frame: .space 128
