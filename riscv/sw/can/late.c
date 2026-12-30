/* What happens to frames while the program is busy with something else? Runs on both computers of
 * fpga/soc_can.v, like two.c, but without ISO-TP: nothing slows the sender down.
 *
 * The letter s makes a computer send BURST frames, one right behind the other. The other one sees the
 * first and then prints four lines, which takes longer than all the frames. Only after that does it
 * look for the rest. It counts those that are in order and sends the count back. */
#include "chipcan.h"

#define UART_DATA (*(volatile unsigned *)0x10000000)
#define UART_STATE (*(volatile unsigned *)0x10000004)
#define LEDS (*(volatile unsigned *)0x10000008)
#define RECEIVED 2U

#define BURST 75U /* more than the ring of 64, less than ring and hardware together */
#define ID_BURST 0x100U
#define ID_COUNT 0x200U
#define QUIET 24000U    /* clocks, 2 ms. A frame takes a quarter of a millisecond */
#define PATIENCE 1200000U /* clocks, 100 ms */

extern uint32_t _bss[], _bss_end[];

static uint32_t clocks(void) {
    uint32_t c;
    __asm__ volatile("csrr %0, mcycle" : "=r"(c));
    return c;
}

static void print(const char *s) {
    while (*s != '\0') {
        UART_DATA = (unsigned char)*s++; /* the store waits for the serial port, up to 1040 clocks */
    }
}

static void print_hex(const char *name, uint32_t v) {
    print(name);
    for (unsigned i = 0; i < 8U; i++, v <<= 4U) {
        UART_DATA = "0123456789abcdef"[v >> 28U];
    }
}

/* False if nothing came for so many clocks. */
static bool wait_for(can_frame_t *f, uint32_t limit) {
    const uint32_t start = clocks();
    while (chipcan_recv(f) != CL_OK) {
        if (clocks() - start > limit) {
            return false;
        }
    }
    return true;
}

static void send(uint32_t id, uint32_t number) {
    can_frame_t f = {.id = id, .len = 8U};
    f.data[0] = (uint8_t)number;
    f.data[7] = (uint8_t)~number;
    while (chipcan_send(&f) == CL_ERR_BUSY) {
    }
}

static void take_burst(can_frame_t *f) {
    for (unsigned i = 0; i < 4U; i++) {
        print("a long report about something else, 64 characters in each line\n");
    }
    uint32_t good = 0U, frames = 0U;
    do {
        good += f->id == ID_BURST && f->data[0] == (uint8_t)frames && f->data[7] == (uint8_t)~frames;
        frames++;
    } while (wait_for(f, QUIET));
    print_hex("frames ", frames);
    print_hex(" in order ", good);
    print(chipcan_lost() ? " lost\n" : "\n");
    send(ID_COUNT, good);
}

int main(void) {
    can_frame_t f;
    for (uint32_t *p = _bss; p < _bss_end; p++) {
        *p = 0U;
    }
    chipcan_init(CHIPCAN_500K);
    print("ready\n");
    for (;;) {
        if (chipcan_recv(&f) == CL_OK) {
            take_burst(&f);
        }
        if ((UART_STATE & RECEIVED) != 0U) {
            (void)UART_DATA;
            for (uint32_t n = 0; n < BURST; n++) {
                send(ID_BURST, n);
            }
            const bool answered = wait_for(&f, PATIENCE) && f.id == ID_COUNT;
            LEDS = answered && f.data[0] == BURST ? 1U : 2U;
            print_hex("the other side got ", answered ? f.data[0] : 0U);
            print("\n");
        }
    }
}
