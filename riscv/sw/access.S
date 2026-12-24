# Directed test of access faults. The memory of tb/tb_core.v is 128 KiB of RAM at
# 0x80000000 and nothing else. The testbench ends the run at any load, store or
# finished instruction outside it, so a missing trap cannot go unseen.
# Expected values are from the privileged specification: causes 1, 5 and 7, and the
# bad address in mtval. A misaligned address outside RAM reports "misaligned": the
# specification allows either order, Spike does the same.
#
#include "directed.h"

    .equ RAM_END, 0x80020000

    .macro fetches n, address       # what an arrival at this address must do
    .set t\n, \address
    arm  \n, 1, \address
    .endm

    .section .text.init
    .globl _start
_start:
    la   a0, data
    la   s1, handler
    csrw mtvec, s1
    li   s1, 0x88
    csrw mstatus, s1
    li   x7, 77
    li   x12, RAM_END

    # ---- loads and stores
    arm  1, 5, 0
t1: lw   x7, 0(x0)
    back 1
    arm  2, 7, 0
t2: sw   x7, 0(x0)
    back 2
    arm  3, 5, RAM_END              # the first word behind the RAM
t3: lw   x7, 0(x12)
    back 3
    arm  4, 7, RAM_END
t4: sw   x7, 0(x12)
    back 4
    arm  5, 5, RAM_END+3
t5: lbu  x7, 3(x12)
    back 5
    arm  6, 7, RAM_END+1
t6: sb   x7, 1(x12)
    back 6
    arm  7, 5, 0x7ffffffe           # the last halfword in front of it
    li   x13, 0x80000000
t7: lh   x7, -2(x13)
    back 7
    arm  8, 7, 0x7ffffffe
t8: sh   x7, -2(x13)
    back 8
    arm  9, 5, 0xfffffffc
t9: lw   x7, -4(x0)
    back 9
    arm  10, 5, 0x10000000          # a serial port in the small computer, nothing here
    li   x13, 0x10000000
t10: lb  x7, 0(x13)
    back 10
    arm  11, 4, 2                   # misaligned wins
t11: lw  x7, 2(x0)
    back 11
    arm  12, 6, RAM_END+1
t12: sh  x7, 1(x12)
    back 12
    is   x7, 77
    li   gp, 13                     # ---- 13: the edges of the RAM still work
    li   x6, 0x1234
    sw   x6, -4(x12)
    lbu  x5, -3(x12)
    is   x5, 0x12
    li   x13, 0x80000000
    lw   x5, 0(x13)
    lw   x6, _start
    bne  x5, x6, fail

    # ---- next to other instructions
    arm  14, 5, 0x40000004          # the address comes from the load before it
    lw   x6, 8(a0)
t14: lw  x7, 4(x6)
    back 14
    is   x7, 77
    li   x11, 88
    arm  15, 5, 0                   # its user waits behind it
t15: lw  x7, 0(x0)
    add  x11, x7, x7
    back 15
    is   x11, 88
    li   x6, 0x5678
    arm  16, 7, 0                   # the older store happens, the younger one does not
    sw   x6, 4(a0)
t16: sw  x6, 0(x0)
    sw   x0, 4(a0)
    back 16
    lw   x5, 4(a0)
    is   x5, 0x5678

    # ---- fetches. The jump itself is fine: it finishes and writes its register
    fetches 17, 0
    jalr x5, 0(x0)
b17: back 17
    la   x6, b17
    bne  x5, x6, fail
    fetches 18, RAM_END
    jr   x12
    back 18
    fetches 19, 0x40000000          # through MRET
    li   x6, 0x40000000
    csrw mepc, x6
    mret
    back 19
    li   x6, 0x00000013             # a nop in the last word, then off the end
    sw   x6, -4(x12)
    fence.i
    fetches 20, RAM_END
    jalr x0, -4(x12)
    back 20
    arm  21, 0, 0x40000002          # misaligned: the jump traps, not the fetch
    li   x6, 0x40000000
t21: jalr x7, 2(x6)
    back 21
    is   x7, 77
    fetches 22, 0x20000000          # twice from the same jump, so the predictor knows it
    li   x6, 0x20000000
    li   x14, 2
b22: jr  x6
    j    fail
r22:
    is   s4, 1
    li   s4, 0
    addi x14, x14, -1
    bnez x14, b22
    finish

    .data
    .align 4
data:
    .word 0x11223344, 0x55667788, 0x40000000
