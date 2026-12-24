# Directed test of the registers that RV32 machine mode requires besides those in
# traps.S: mstatush, the two counters and the event counters. Every expected value
# is written by hand from the privileged specification, "Hardware Performance
# Monitor", and from the Zicsr rule that a written counter is not also incremented.
#
#include "directed.h"

    .section .text.init
    .globl _start
_start:
    la   s1, fail                   # until the handler below, any trap is a failure
    csrw mtvec, s1
    li   x5, -1

    li   gp, 1                      # ---- 1: mstatush: little-endian only, so 0
    csrr x6, 0x310
    csrw 0x310, x5
    reads 0x310, 0

    li   gp, 2                      # ---- 2: the event counters may read 0, but they exist
    .set n, 3
    .rept 29
    csrw 0xB00+n, x5              # mhpmcounter3 to 31
    reads 0xB00+n, 0
    csrw 0xB80+n, x5              # mhpmcounter3h to 31h
    reads 0xB80+n, 0
    csrw 0x320+n, x5              # mhpmevent3 to 31
    reads 0x320+n, 0
    .set n, n + 1
    .endr

    li   gp, 3                      # ---- 3: minstret counts, and a write is not counted
    csrwi minstret, 0
    csrr x6, minstret
    csrr x7, minstret
    nop
    nop
    csrr x13, minstret
    is   x6, 0
    is   x7, 1
    is   x13, 4

    li   gp, 4                      # ---- 4: it has 64 bits, each half can be written
    csrwi minstreth, 5
    csrw minstret, x5
    csrr x6, minstret
    csrr x7, minstret
    csrr x13, minstreth
    is   x6, -1
    is   x7, 0
    is   x13, 6
    csrw minstret, x5
    csrw minstreth, x5              # this write is not counted in the other half either
    csrr x6, minstret
    csrr x7, minstreth
    is   x6, -1
    is   x7, 0

    li   gp, 5                      # ---- 5: thrown away instructions do not count
    csrwi minstret, 0
    beq  x0, x0, 1f
    nop
    nop
1:  csrr x6, minstret
    is   x6, 1

    li   gp, 6                      # ---- 6: loads, stores and the user of a load count once
    la   a0, data
    csrwi minstret, 0
    lw   x6, 0(a0)
    addi x6, x6, 1
    sw   x6, 0(a0)
    lw   x7, 0(a0)
    csrr x13, minstret
    is   x13, 4
    is   x7, 0x11223345

    li   gp, 7                      # ---- 7: set and clear bits. Without a write it counts
    csrwi minstret, 0
    csrrsi x6, minstret, 16
    csrrci x7, minstret, 16
    csrrs x13, minstret, x0
    csrr x12, minstret
    is   x6, 0
    is   x7, 16
    is   x13, 0
    is   x12, 1

    li   gp, 8                      # ---- 8: an instruction that traps does not retire
    la   s1, 2f
    csrw mtvec, s1
    csrwi minstret, 0
    nop
    ecall
    j    fail
    .align 2
2:  csrr x6, minstret
    is   x6, 1

    li   gp, 9                      # ---- 9: mcycle counts clocks, not instructions
    csrwi mcycleh, 0
    csrwi mcycle, 0
    csrwi minstret, 0
    li   x12, 50
3:  lw   x6, 0(a0)
    sw   x6, 4(a0)
    addi x12, x12, -1
    bnez x12, 3b
    csrr x7, mcycle
    csrr x13, minstret
    is   x13, 202                    # li, 50 rounds of 4, the read of mcycle
    li   x12, 252                   # and each of the 50 stores waits for its load
    bltu x7, x12, fail
    li   x12, 5000                   # and not wildly more
    bgeu x7, x12, fail
    reads mcycleh, 0

    li   gp, 10                     # ---- 10: mcycle has 64 bits, each half can be written
    csrwi mcycleh, 7
    csrw mcycle, x5
    nop
    nop
    csrr x6, mcycle
    reads mcycleh, 8
    li   x12, 1000
    bgeu x6, x12, fail
    csrw mcycle, x5                 # two clocks later at the latest it has wrapped again
    nop
    nop
    csrwi mcycleh, 3
    reads mcycleh, 3

    # ---- neighbours that are not required, and not there
    la   s1, handler
    csrw mtvec, s1
    li   s1, 0x88
    csrw mstatus, s1
    bad  11, 0xb01023f3             # between mcycle and minstret
    bad  12, 0xb20023f3             # behind mhpmcounter31
    bad  13, 0xb81023f3             # between mcycleh and minstreth
    bad  14, 0xba0023f3             # behind mhpmcounter31h
    bad  15, 0x322023f3             # minstretcfg, in front of mhpmevent3
    bad  16, 0x34d023f3             # behind the trap registers
    bad  17, 0x320023f3             # mcountinhibit: optional
    bad  18, 0x306023f3             # mcounteren: only with user mode
    bad  19, 0x723023f3             # mhpmevent3h: only with Sscofpmf
    bad  20, 0xc02023f3             # instret: only with Zicntr
    finish

    .data
    .align 4
data:
    .word 0x11223344, 0
