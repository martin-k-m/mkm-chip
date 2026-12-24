# Shared by the directed tests sw/traps.S, counters.S and access.S.
# They store 1 to tohost if all is right, or 2 * (case number) + 1 at the first
# thing that is wrong.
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

    .macro finish                   # the end of every test, and its trap handler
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

    .section .tohost, "aw", @progbits
    .globl tohost, fromhost
    .align 6
tohost:   .dword 0
fromhost: .dword 0
    .endm
