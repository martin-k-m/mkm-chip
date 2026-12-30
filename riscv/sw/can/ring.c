/* Takes frames out of a full ring while more arrive. Only for tb/tb_ring.v, which is in the place of the
 * CAN node: it has 64 frames at once, and two more some clocks after the write to the first CAN word.
 * Green LED: all 66 came, in order and undamaged. Red: not. */
#include "chipcan.h"

#define LEDS (*(volatile unsigned *)0x10000008)
#define MARK (*(volatile unsigned *)0x10000020) /* 1: begin, 2: two frames are out */
#define FRAMES (CHIPCAN_RING + 2U)

extern uint32_t _bss[], _bss_end[];

static uint32_t clocks(void) {
    uint32_t c;
    __asm__ volatile("csrr %0, mcycle" : "=r"(c));
    return c;
}

int main(void) {
    can_frame_t f;
    bool good = true;
    for (uint32_t *p = _bss; p < _bss_end; p++) {
        *p = 0U;
    }
    chipcan_init(CHIPCAN_500K);
    for (const uint32_t start = clocks(); clocks() - start < 6000U;) {
        /* the handler fills the ring meanwhile */
    }
    MARK = 1U;
    for (uint32_t n = 0; n < FRAMES; n++) {
        const uint32_t start = clocks();
        while (chipcan_recv(&f) != CL_OK) {
            if (clocks() - start > 5000U) {
                LEDS = 2U;
                for (;;) {
                }
            }
        }
        if (n == 1U) {
            MARK = 2U;
        }
        good = good && f.id == 0x100U + n && f.len == 8U;
        for (unsigned i = 0; i < 8U; i++) {
            good = good && f.data[i] == (uint8_t)(n + i);
        }
    }
    LEDS = good ? 1U : 2U;
    for (;;) {
    }
}
