# Start-up code for the C programs: clear the registers, set the stack, call
# main, keep its result, then store 1 to tohost to say "done".
    .section .text.init
    .globl _start
_start:
    .irp r, 1,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
    li   x\r, 0
    .endr
    la   sp, _stack_top
    call main
    la   t0, result
    sw   a0, 0(t0)
    la   t0, tohost
    li   t1, 1
    sw   t1, 0(t0)
1:  j    1b

    .section .tohost, "aw", @progbits
    .globl tohost, fromhost
    .align 6
tohost:   .dword 0
fromhost: .dword 0
    .data
    .globl result
    .align 2
result:   .word 0
