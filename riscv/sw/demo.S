# The short program in docs/img/pipeline.svg: one of each kind of hazard.
    .section .text.init
    .globl _start
    .option norelax
_start:
    lui  x10, 0x80001
    addi x1, x0, 5
    add  x2, x1, x1          # x1 from MEM, twice
    sub  x3, x2, x1          # x2 from MEM, x1 from WB
    sw   x3, 0(x10)          # x3 from MEM
    lw   x4, 0(x10)
    add  x5, x4, x2          # needs the load: waits one clock
    bne  x5, x0, skip        # taken: the next two are thrown away
    addi x6, x0, 1
    addi x7, x0, 2
skip:
    or   x8, x5, x4
    lui  x9, %hi(tohost)
    sw   x1, %lo(tohost)(x9)
1:  j    1b
    .section .tohost, "aw", @progbits
    .globl tohost, fromhost
    .align 6
tohost:   .dword 0
fromhost: .dword 0
