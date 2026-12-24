/* What happens at addresses where the small computer has nothing. The testbench
 * sends one byte first. For every access the handler notes the cause, and the
 * program prints it as a digit. The received byte must survive all of them. */
#define UART_DATA  (*(volatile unsigned *)0x10000000)
#define UART_STATE (*(volatile unsigned *)0x10000004)
#define RECEIVED   2u

static volatile unsigned cause;

/* Saves mcause and goes on behind the bad load or store. After a bad jump, mepc is
 * where the jump went, so go on behind the jump: its return address is in ra. */
__attribute__((naked, aligned(4))) static void handler(void) {
    __asm__ volatile(
        "csrr t5, mcause\n la t6, cause\n sw t5, 0(t6)\n"
        "addi t5, t5, -1\n csrr t6, mepc\n addi t6, t6, 4\n bnez t5, 1f\n mv t6, ra\n"
        "1: csrw mepc, t6\n mret");
}

#define TRY(code, address) do { \
    cause = 0; \
    __asm__ volatile(code :: [a] "r"(address), [x] "r"('X') : "t4", "t5", "t6", "ra", "memory"); \
    UART_DATA = '0' + cause; \
} while (0)

int main(void) {
    __asm__ volatile("csrw mtvec, %0" :: "r"(handler));
    while (!(UART_STATE & RECEIVED)) ;
    TRY("lw t4, 0(%[a])", 0);
    TRY("lb t4, 0(%[a])", 0x0fffffff);
    TRY("sw %[x], 0(%[a])", 0);
    TRY("sb %[x], 0(%[a])", 0x10000010);
    TRY("sw %[x], 0(%[a])", 0x80001000);     /* the first word behind the RAM */
    TRY("lw t4, 0(%[a])", 0x90000000);
    TRY("jalr ra, 0(%[a])", 0);
    TRY("jalr ra, 0(%[a])", 0x80001000);
    UART_DATA = UART_STATE & RECEIVED ? UART_DATA : '-';
    for (;;) ;
}
