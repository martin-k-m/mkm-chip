/* An error in a program that uses the interrupt driver, and the worst kind: the stack pointer itself is
 * wrong. The trap handler must report it all the same, with the red LED. Runs on fpga/soc_can.v. */
#include "chipcan.h"

#define UART_DATA (*(volatile unsigned *)0x10000000)

extern uint32_t _bss[], _bss_end[];

int main(void) {
    for (uint32_t *p = _bss; p < _bss_end; p++) {
        *p = 0U;
    }
    chipcan_init(CHIPCAN_500K);
    for (const char *s = "ready\n"; *s != '\0'; s++) {
        UART_DATA = (unsigned char)*s;
    }
    __asm__ volatile("addi sp, sp, 2\n sw zero, 0(sp)"); /* misaligned: traps */
    for (;;) {
    }
}
