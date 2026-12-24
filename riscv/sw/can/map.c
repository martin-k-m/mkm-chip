/* Checks the memory map of fpga/soc_can.v from the inside. One letter for each group, large if it is
 * right: M the big RAM, C the constants, N the CAN words, T the addresses that must trap. */
#define W(a) (*(volatile unsigned *)(a))
#define H(a) (*(volatile unsigned short *)(a))
#define B(a) (*(volatile unsigned char *)(a))
#define CAN 0x10000020U

static volatile unsigned cause;
static const unsigned constant = 0x12345678U;

__attribute__((naked, aligned(4))) static void handler(void) { /* notes the cause, skips the access */
    __asm__ volatile("csrr t5, mcause\n la t6, cause\n sw t5, 0(t6)\n"
                     "csrr t6, mepc\n addi t6, t6, 4\n csrw mepc, t6\n mret");
}
#define TRY(code, address) (cause = 0, access_##code(address), cause)
static void access_load(unsigned a) { __asm__ volatile("lw t4, 0(%0)" ::"r"(a) : "t4", "t5", "t6", "memory"); }
static void access_store(unsigned a) { __asm__ volatile("sw zero, 0(%0)" ::"r"(a) : "t5", "t6", "memory"); }

static void say(char letter, int good) { W(0x10000000) = (unsigned)(good ? letter : letter + 32); }

int main(void) {
    __asm__ volatile("csrw mtvec, %0" ::"r"(handler));

    /* Every address bit of the big RAM, both of its halves, then single bytes. */
    int good = 1;
    W(0x80004000) = 0xA5A50000U;
    W(0x80008000) = 0xA5A5FFFFU;
    for (unsigned bit = 4U; bit < 0x4000U; bit <<= 1U) {
        W(0x80004000U + bit) = bit;
        W(0x80008000U + bit) = ~bit;
    }
    for (unsigned bit = 4U; bit < 0x4000U; bit <<= 1U) {
        good &= W(0x80004000U + bit) == bit && W(0x80008000U + bit) == ~bit;
    }
    good &= W(0x80004000) == 0xA5A50000U && W(0x80008000) == 0xA5A5FFFFU;
    W(0x80004010) = 0x11223344U;
    B(0x80004011) = 0xAAU;
    H(0x80004012) = 0xBBCCU;
    good &= W(0x80004010) == 0xBBCCAA44U && B(0x80004013) == 0xBBU;
    say('M', good);

    /* The constants came with the configuration. The RAM around them takes stores. */
    W(0x800023F0) = 0U;
    B(0x800023F2) = 0x77U;
    good = *(volatile const unsigned *)&constant == 0x12345678U && W(0x800023F0) == 0x00770000U;
    W(0x800003F0) = 0xFFFFFFFFU; /* a store to the program goes nowhere */
    good &= W(0x800023F0) == 0x00770000U;
    say('C', good);

    /* The CAN words answer, a store of a byte does nothing, and the LEDs and the serial port stay out of it. */
    W(CAN + 0x14U) = 0x03041100U;
    good = W(CAN + 0x14U) == 0x03041100U && W(CAN + 0x10U) == 3U;
    B(CAN + 0x14U) = 0x55U;
    B(CAN + 0x17U) = 0x80U;
    H(CAN + 0x16U) = 0x8000U;
    good &= W(CAN + 0x14U) == 0x03041100U;
    W(CAN + 0x08U) = 3U; /* same low address bits as the LEDs */
    W(0x10000014) = 'x'; /* nothing is there */
    say('N', good);

    good = TRY(load, 0x10000040U) == 5U && TRY(store, 0x10000040U) == 7U && TRY(load, 0x80010000U) == 5U &&
           TRY(store, 0x7FFFFFFCU) == 7U && TRY(load, 0x8000FFF0U) == 0U && TRY(load, 0x1000003CU) == 0U;
    say('T', good);
    W(0x10000000) = '\n';
    for (;;) {
    }
}
