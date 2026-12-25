/* Runs on fpga/soc_can.v, the same program on both computers. They talk over CAN with the ISO-TP
 * code of mkm-can.
 *
 * Every computer answers: it takes a message, turns all its bits around and sends it back.
 * A letter on the serial port makes it ask instead:
 *   a 5 bytes, one frame    b 100 bytes    c 600    d 4095, the longest ISO-TP message
 *   e 100 bytes, and pauses of 2 ms (STmin) between the frames of the answer
 * It sends a message, waits for the answer, compares it and prints one line. If no good answer comes
 * it tries again, 8 times in all, and then prints FAIL and lights the red LED. ISO-TP itself repeats
 * nothing. A try ends when no frame moved for QUIET_MS, or when it took too long in all. The
 * hardware repeats a frame for ever if nobody acknowledges it, so such a frame is then thrown away.
 * Only one computer may ask at a time: one that asks does not answer. */
#include "chipcan.h"

#define UART_DATA (*(volatile unsigned *)0x10000000)
#define UART_STATE (*(volatile unsigned *)0x10000004)
#define LEDS (*(volatile unsigned *)0x10000008)
#define RECEIVED 2U

#define CLOCKS_PER_MS 12000U
#define QUIET_MS 20U     /* no frame came, and the hardware took none, for so long: nothing will come */
#define LIMIT_MS(len) (50U + ((len) >> 2U)) /* for a whole try. Without errors it takes about 0.08 ms per byte */
#define TRIES 8U

/* The answering side listens to ID_ASK. Block size 16: never more frames on the way than fit
 * in the hardware buffer. */
#define ID_ASK 0x7E0U
#define ID_ANSWER 0x7E8U

extern uint32_t _bss[], _bss_end[];

static chipcan_link_t link;
static uint8_t question[ISOTP_MAX_MESSAGE];
static uint8_t received[ISOTP_MAX_MESSAGE];
static unsigned bus_offs;

static uint32_t now_ms(void) {
    static uint32_t ms, last;
    uint32_t clocks;
    __asm__ volatile("csrr %0, mcycle" : "=r"(clocks));
    while (clocks - last >= CLOCKS_PER_MS) {
        last += CLOCKS_PER_MS;
        ms++;
    }
    return ms;
}

static void print(const char *s) {
    while (*s != '\0') {
        UART_DATA = (unsigned char)*s++; /* the store waits for the serial port */
    }
}

static void print_hex(const char *name, uint32_t v) {
    print(name);
    for (unsigned i = 0; i < 8U; i++, v <<= 4U) {
        UART_DATA = "0123456789abcdef"[v >> 28U];
    }
}

/* Adler-32. 65536 is 15 more than the modulus 65521, which saves a division. */
static uint32_t reduce(uint32_t v) {
    while (v >= 65536U) {
        const uint32_t high = v >> 16U;
        v = (v & 0xFFFFU) + (high << 4U) - high;
    }
    return v >= 65521U ? v - 65521U : v;
}

static uint32_t checksum(const uint8_t *data, size_t len) {
    uint32_t a = 1U, b = 0U; /* 4095 bytes do not overflow b */
    for (size_t i = 0; i < len; i++) {
        a += data[i];
        b += a;
    }
    return reduce(b) << 16U | reduce(a);
}

static void listen(uint32_t from, uint32_t to, uint8_t stmin) {
    const isotp_cfg_t cfg = {.tx_id = to, .rx_id = from, .frame_len = 8U, .block_size = CHIPCAN_RX_FRAMES,
                             .stmin = stmin, .pad_byte = 0xCCU, .timeout_ms = QUIET_MS};
    link.has_waiting = false;
    link.sent = false;
    link.gap = false;
    (void)isotp_init(&link.tp, &cfg, received, sizeof received);
}

/* One round of everything. True if a frame came, or the hardware took one. A frame that the hardware
 * only repeats does not count. */
static bool work(void) {
    static bool off;
    const bool now_off = chipcan_recover();
    if (now_off && !off) {
        bus_offs++;
    }
    off = now_off;
    return chipcan_poll(&link, now_ms);
}

static uint32_t begun, last_move, limit;

static void start_clock(size_t len) {
    begun = now_ms();
    last_move = begun;
    limit = LIMIT_MS(len);
}

/* work(), and false if it is time to give up. */
static bool work_in_time(void) {
    const bool moved = work();
    const uint32_t now = now_ms();
    if (moved) {
        last_move = now;
    }
    return now - last_move <= QUIET_MS && now - begun <= limit;
}

/* A frame that nobody acknowledged would go out before everything that comes later. Only a reset of the
 * node takes it back. That also clears the error counters and the received frames. Not in bus-off: a
 * reset would cut the wait of 128 x 11 bits short. There the frame stays, and goes out afterwards. */
static void drop_stuck_frame(void) {
    if (!chipcan_idle() && !chipcan_recover()) {
        chipcan_init(CHIPCAN_500K);
    }
}

static void answer(void) {
    const uint8_t *data;
    size_t len;
    if (isotp_rx_take(&link.tp, &data, &len) != CL_OK) {
        return;
    }
    const uint32_t sum = checksum(received, len);
    for (size_t i = 0; i < len; i++) {
        received[i] ^= 0xFFU;
    }
    (void)isotp_send(&link.tp, received, len, now_ms());
    start_clock(len);
    bool in_time = true;
    while (in_time && (isotp_tx_state(&link.tp) != ISOTP_TX_IDLE || link.has_waiting || !chipcan_idle())) {
        in_time = work_in_time();
    }
    const bool sent = in_time && isotp_tx_result(&link.tp) == CL_OK;
    if (sent) {
        isotp_rx_release(&link.tp);
    } else {
        drop_stuck_frame();
        listen(ID_ASK, ID_ANSWER, 0U);
    }
    print_hex(sent ? "took " : "gave up ", len);
    print_hex(" ", sum);
    print(chipcan_lost() ? " lost\n" : "\n");
}

static bool exchange(size_t len) {
    const uint8_t *data;
    size_t got;
    (void)isotp_send(&link.tp, question, len, now_ms());
    start_clock(len);
    while (isotp_rx_take(&link.tp, &data, &got) != CL_OK) {
        if (!work_in_time()) {
            drop_stuck_frame();
            return false;
        }
    }
    bool same = got == len;
    for (size_t i = 0; i < len && same; i++) {
        same = (data[i] ^ 0xFFU) == question[i];
    }
    isotp_rx_release(&link.tp);
    return same;
}

static void ask(size_t len, uint8_t stmin) {
    uint32_t x = len; /* xorshift32, so that every length has other bytes */
    for (size_t i = 0; i < len; i++) {
        x ^= x << 13U;
        x ^= x >> 17U;
        x ^= x << 5U;
        question[i] = (uint8_t)x;
    }
    unsigned tries = 1U;
    bool good = exchange(len);
    while (!good && tries < TRIES) {
        listen(ID_ANSWER, ID_ASK, stmin);
        tries++;
        good = exchange(len);
    }
    LEDS = good ? 1U : 2U;
    print(good ? "good" : "FAIL");
    print_hex(" ", len);
    print_hex(" ", checksum(question, len));
    print_hex(" tries ", tries);
    print_hex(" bus-off ", bus_offs);
    print(chipcan_lost() ? " lost\n" : "\n");
}

int main(void) {
    for (uint32_t *p = _bss; p < _bss_end; p++) {
        *p = 0U;
    }
    chipcan_init(CHIPCAN_500K);
    listen(ID_ASK, ID_ANSWER, 0U);
    print("ready\n");
    for (;;) {
        (void)work();
        answer();
        if ((UART_STATE & RECEIVED) != 0U) {
            static const uint16_t lengths[] = {5U, 100U, 600U, 4095U, 100U};
            const unsigned which = (UART_DATA & 0xFFU) - 'a';
            if (which < sizeof lengths / sizeof lengths[0]) {
                const uint8_t stmin = which == 4U ? 2U : 0U;
                listen(ID_ANSWER, ID_ASK, stmin);
                ask(lengths[which], stmin);
                listen(ID_ASK, ID_ANSWER, 0U);
            }
        }
    }
}
