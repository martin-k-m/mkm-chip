# Start-up code for the C programs: clear the registers, set the stack, call
# main, keep its result, then store 1 to tohost to say "done".
# A trap that the program did not expect ends in `fault`: it says so where one can
# see it, and stays there. Where that is comes from the linker script: the red LED
# in soc.ld, a fail code in tohost in link.ld. mcause, mepc and mtval keep the rest.
    .section .text.init
    .globl _start
_start:
    la   t0, fault
    csrw mtvec, t0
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

    .globl fault
    .align 2                        # mtvec has no room for the low two bits
fault:
    la   t0, _fault_port
    la   t1, _fault_code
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
