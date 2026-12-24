# Directed test of traps and the CSRs. Every expected value is written here by
# hand, from the privileged specification. It stores 1 to tohost if all is right,
# or 2 * (case number) + 1 at the first thing that is wrong.
#
# A case says what must happen (`arm`), runs the code, and continues at its label
# r<n> through the handler. The label t<n> marks the instruction that must trap.
#   s0  what this case expects      s4  traps since `arm`
#   gp  number of the case          a0  test data          s1, s2  scratch

    .macro arm n, cause, tval
    .pushsection .data
    .align 2
e\n: .word \cause, \tval, t\n, r\n
    .popsection
    la   s0, e\n
    li   s4, 0
    li   gp, \n
    .endm

    .macro is reg, value            # the register must hold this value
    li   s2, \value
    bne  \reg, s2, fail
    .endm

    .macro reads csr, value         # so must the CSR
    csrr s1, \csr
    is   s1, \value
    .endm

    .macro back n                   # behind the MRET: one trap, interrupts on again
    j    fail                       # the instruction at t<n> did not trap
r\n:
    reads mstatus, 0x1888
    is   s4, 1
    .endm

    .macro bad n, word              # this word is no legal instruction here
    arm  \n, 2, \word
t\n: .word \word
    back \n
    .endm

    .section .text.init
    .globl _start
_start:
    li   gp, 1                      # ---- 1: what each CSR keeps of a write
    li   x5, -1
    reads mstatus, 0x1800           # after reset: MPP reads 3, interrupts off
    csrw mstatus, x5
    reads mstatus, 0x1888           # only MIE and MPIE can change
    csrw mstatus, x0
    reads mstatus, 0x1800
    csrw mtvec, x5
    reads mtvec, 0xfffffffc
    csrw mepc, x5
    reads mepc, 0xfffffffc
    csrw mcause, x5
    reads mcause, 0xffffffff
    csrw mtval, x5
    reads mtval, 0xffffffff
    csrw misa, x5
    reads misa, 0x40000100          # RV32I
    csrw mie, x5
    reads mie, 0
    csrw mip, x5
    reads mip, 0
    reads mhartid, 0
    reads mvendorid, 0

    li   gp, 2                      # ---- 2: the six CSR instructions
    li   x6, 0x0ff0
    csrrw x5, mscratch, x6
    csrrw x5, mscratch, x6
    is   x5, 0x0ff0
    li   x6, 0xf00f
    csrrs x5, mscratch, x6
    is   x5, 0x0ff0
    csrrc x5, mscratch, x6
    is   x5, 0xffff
    csrrwi x5, mscratch, 21
    is   x5, 0x0ff0
    csrrsi x5, mscratch, 10
    is   x5, 21
    csrrci x5, mscratch, 16
    is   x5, 31
    csrrw x5, mscratch, x5          # the old value and the new one swap
    is   x5, 15
    reads mscratch, 31
    csrrs x0, mscratch, x0
    csrrci x0, mscratch, 0
    reads mscratch, 31

    la   a0, data
    la   s1, handler
    csrw mtvec, s1
    li   s1, 0x88
    csrw mstatus, s1

    # ---- each cause: mcause, mepc, mtval, and nothing written
    arm  3, 11, 0
t3: ecall
    back 3
    arm  4, 3, t4
t4: ebreak
    back 4
    li   x7, 77
    arm  5, 4, data+1
t5: lh   x7, 1(a0)
    back 5
    is   x7, 77
    arm  6, 4, data+2
t6: lw   x7, 2(a0)
    back 6
    is   x7, 77
    arm  7, 6, data+3
t7: sh   x7, 3(a0)
    back 7
    arm  8, 6, data+1
t8: sw   x7, 1(a0)
    back 8
    lw   x5, 0(a0)
    is   x5, 0x11223344
    lw   x5, 4(a0)
    is   x5, 0x55667788
    arm  9, 0, r9+2
t9: jal  x7, r9 + 2
    back 9
    is   x7, 77
    la   x6, r10
    arm  10, 0, r10+2
t10: jalr x7, 3(x6)                 # bit 0 is dropped, bit 1 is the problem
    back 10
    is   x7, 77
    arm  11, 0, r11+2
t11: beq x7, x7, r11 + 2
    back 11
    li   gp, 12
    bne  x7, x7, r11 + 2            # not taken: no trap
    wfi                             # does nothing here
    fence

    # ---- instructions that do not exist
    bad  13, 0x00000000
    bad  14, 0xffffffff
    bad  15, 0x00053023             # sd x0, 0(a0)
    bad  16, 0x02039393             # slli x7, x7, 32
    bad  17, 0x02738333             # mul
    bad  18, 0x10200073             # sret: no supervisor mode
    bad  19, 0x30200173             # mret with a register field that is not 0
    bad  20, 0x7c0023f3             # read CSR 0x7c0
    bad  21, 0xf1401073             # write mhartid
    bad  22, 0xc00023f3             # read cycle: not in this core
    is   x7, 77
    lw   x5, 0(a0)
    is   x5, 0x11223344

    # ---- a trap next to a load, a store, a CSR write or a jump
    arm  23, 4, data+9            # the address comes from the load before it
    lw   x6, 8(a0)
t23: lw  x7, 1(x6)
    back 23
    is   x7, 77
    li   x11, 88
    arm  24, 4, data+1            # traps while its user stalls behind it
t24: lw  x7, 1(a0)
    add  x11, x7, x7
    back 24
    is   x11, 88
    arm  25, 11, 0                  # an older load is still open
    lw   x6, 0(a0)
t25: ecall
    back 25
    is   x6, 0x11223344
    li   x6, 0x1234
    arm  26, 3, t26                 # an older store must still happen
    sw   x6, 12(a0)
t26: ebreak
    back 26
    lw   x5, 12(a0)
    is   x5, 0x1234
    arm  27, 11, 0                  # a younger store must not
t27: ecall
    sw   x0, 0(a0)
    back 27
    lw   x5, 0(a0)
    is   x5, 0x11223344
    csrwi mscratch, 9
    arm  28, 2, 0                   # nor a younger CSR write
t28: .word 0
    csrwi mscratch, 0
    back 28
    reads mscratch, 9
    arm  29, 11, 0                  # nor a younger trap
t29: ecall
    ebreak
    back 29
    arm  30, 2, 0x30200173          # two loads, then a trap, then a jump
    lw   x5, 0(a0)
    lw   x6, 4(a0)
t30: .word 0x30200173
    j    fail
    back 30
    is   x6, 0x55667788
    arm  31, 11, 0                  # MRET goes straight to an instruction that traps
    la   s1, t31
    csrw mepc, s1
    mret
    j    fail
t31: ecall
    back 31

    # ---- 32: a trap inside a trap handler
    li   gp, 32
    la   s1, outer
    csrw mtvec, s1
    ecall
    j    fail
    .align 2
outer:
    la   s1, inner
    csrw mtvec, s1
again:
    ebreak
    j    fail
    .align 2
inner:
    reads mcause, 3
    csrr s1, mepc
    la   s2, again
    bne  s1, s2, fail
    reads mstatus, 0x1800           # interrupts were off already
    la   s1, resume
    csrw mepc, s1
    mret
    j    fail
resume:
    reads mstatus, 0x1880           # and stay off

    li   gp, 0
    j    report
fail:
    slli gp, gp, 1
report:
    ori  gp, gp, 1
    la   s1, tohost
    sw   gp, 0(s1)
1:  j    1b

    .align 2
handler:
    csrr s1, mcause
    lw   s2, 0(s0)
    bne  s1, s2, fail
    csrr s1, mtval
    lw   s2, 4(s0)
    bne  s1, s2, fail
    csrr s1, mepc
    lw   s2, 8(s0)
    bne  s1, s2, fail
    reads mstatus, 0x1880           # MIE moved to MPIE
    addi s4, s4, 1
    lw   s1, 12(s0)
    csrw mepc, s1
    mret

    .data
    .align 4
data:
    .word 0x11223344, 0x55667788, data + 8, 0

    .section .tohost, "aw", @progbits
    .globl tohost, fromhost
    .align 6
tohost:   .dword 0
fromhost: .dword 0
