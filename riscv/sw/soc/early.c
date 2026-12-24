/* A trap in a program that never set up a trap handler. It must print x once and
 * then stop with the red LED on: that is what sw/crt0.S promises. */
int main(void) {
    *(volatile unsigned *)0x10000000 = 'x';
    __asm__ volatile("ecall");
    *(volatile unsigned *)0x10000000 = '?';
    return 0;
}
