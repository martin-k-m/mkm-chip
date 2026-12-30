#include "chipcan.h"

typedef struct {
    uint32_t id, data[2], len; /* write: the frame to send. read: the oldest received one */
    uint32_t status;           /* write: command */
    uint32_t setup, errors, unused;
} regs_t;
#define CAN ((volatile regs_t *)0x10000020)

#define ID_EXT 0x80000000U
#define ID_RTR 0x40000000U

#define STATUS_TX_FREE 0x01U
#define STATUS_TX_IDLE 0x02U
#define STATUS_RX_FRAME 0x04U
#define STATUS_RX_LOST 0x08U
#define STATUS_BUS_OFF 0x20U

#define COMMAND_RX_NEXT 0x1U
#define COMMAND_CLEAR_LOST 0x2U
#define COMMAND_RECOVER 0x8U

#define SETUP_ENABLE 0x80000000U

#ifndef CHIPCAN_POLL
/* Received frames, as the four words of the hardware. The interrupt handler is the only one that
 * writes `head`, chipcan_recv the only one that writes `tail`. So neither needs a lock. Both only
 * count up, and head - tail is the number of frames that wait. */
typedef struct { uint32_t word[4]; } slot_t;
static volatile slot_t ring[CHIPCAN_RING];
static volatile uint32_t head, tail;

#define MIE_MEIE 0x800U
#define MSTATUS_MIE 0x8U

static void interrupts_off(void) {
    __asm__ volatile("csrc mie, %0" ::"r"(MIE_MEIE) : "memory");
}

static void interrupts_on(void) {
    __asm__ volatile("csrs mie, %0" ::"r"(MIE_MEIE) : "memory");
}

/* The hardware keeps the line up as long as it has a frame. If the ring is full, the frames stay in the
 * hardware, which has room for 16 more, and the interrupt is off until chipcan_recv has made room. */
__attribute__((interrupt("machine"), used)) static void on_frame(void) {
    while ((CAN->status & STATUS_RX_FRAME) != 0U) {
        if (head - tail == CHIPCAN_RING) {
            interrupts_off();
            break;
        }
        volatile slot_t *s = &ring[head % CHIPCAN_RING];
        s->word[0] = CAN->id;
        s->word[1] = CAN->data[0];
        s->word[2] = CAN->data[1];
        s->word[3] = CAN->len;
        head = head + 1U; /* only now is the frame there */
        CAN->status = COMMAND_RX_NEXT;
    }
}

/* Every trap comes here. Bit 31 of mcause is 0 for an error in the program, and crt0.S reports that. The
 * stack pointer may be what is wrong, so nothing goes to the stack before this is clear. */
__attribute__((naked, aligned(4))) static void on_trap(void) {
    __asm__ volatile("csrw mscratch, t0\n"
                     "csrr t0, mcause\n"
                     "bltz t0, 1f\n"
                     "j fault\n"
                     "1: csrr t0, mscratch\n"
                     "j on_frame\n");
}

void chipcan_init(uint32_t timing) {
    interrupts_off();
    CAN->setup = 0U;
    tail = head;
    __asm__ volatile("csrw mtvec, %0" ::"r"(on_trap));
    CAN->setup = timing | SETUP_ENABLE;
    interrupts_on();
    __asm__ volatile("csrs mstatus, %0" ::"r"(MSTATUS_MIE));
}
#else
void chipcan_init(uint32_t timing) {
    CAN->setup = 0U;
    CAN->setup = timing | SETUP_ENABLE;
}
#endif

cl_status_t chipcan_send(const can_frame_t *f) {
    const cl_status_t st = can_frame_validate(f);
    if (st != CL_OK) {
        return st;
    }
    if ((f->flags & CAN_FLAG_FD) != 0U) {
        return CL_ERR_RANGE;
    }
    if ((CAN->status & STATUS_TX_FREE) == 0U) {
        return CL_ERR_BUSY;
    }
    CAN->id = f->id | ((f->flags & CAN_FLAG_EXT) != 0U ? ID_EXT : 0U) |
              ((f->flags & CAN_FLAG_RTR) != 0U ? ID_RTR : 0U);
    for (unsigned w = 0; w < 2U; w++) {
        const uint8_t *d = &f->data[4U * w];
        CAN->data[w] = d[0] | (uint32_t)d[1] << 8U | (uint32_t)d[2] << 16U | (uint32_t)d[3] << 24U;
    }
    CAN->len = f->len; /* this sends it */
    return CL_OK;
}

static void unpack(can_frame_t *f, const volatile uint32_t word[4]) {
    const uint32_t id = word[0];
    f->id = id & CAN_ID_EXT_MASK;
    f->flags = (uint8_t)(((id & ID_EXT) != 0U ? CAN_FLAG_EXT : 0U) | ((id & ID_RTR) != 0U ? CAN_FLAG_RTR : 0U));
    const uint32_t len = word[3];
    f->len = (uint8_t)(len > CAN_MAX_DATA_CLASSIC ? CAN_MAX_DATA_CLASSIC : len);
    for (unsigned w = 0; w < 2U; w++) {
        uint32_t v = word[1U + w];
        for (unsigned i = 0; i < 4U; i++, v >>= 8U) {
            f->data[4U * w + i] = (uint8_t)v;
        }
    }
}

#ifndef CHIPCAN_POLL
cl_status_t chipcan_recv(can_frame_t *f) {
    if (head == tail) {
        return CL_AGAIN;
    }
    unpack(f, ring[tail % CHIPCAN_RING].word);
    tail = tail + 1U;
    interrupts_on(); /* the handler switched itself off if the ring was full */
    return CL_OK;
}
#else
cl_status_t chipcan_recv(can_frame_t *f) {
    if ((CAN->status & STATUS_RX_FRAME) == 0U) {
        return CL_AGAIN;
    }
    unpack(f, (const volatile uint32_t *)CAN); /* the first four registers */
    CAN->status = COMMAND_RX_NEXT;
    return CL_OK;
}
#endif

bool chipcan_idle(void) {
    return (CAN->status & STATUS_TX_IDLE) != 0U;
}

bool chipcan_lost(void) {
    if ((CAN->status & STATUS_RX_LOST) == 0U) {
        return false;
    }
    CAN->status = COMMAND_CLEAR_LOST;
    return true;
}

bool chipcan_recover(void) {
    if ((CAN->status & STATUS_BUS_OFF) == 0U) {
        return false;
    }
    CAN->status = COMMAND_RECOVER;
    return true;
}

uint32_t chipcan_errors(void) {
    return CAN->errors;
}

/* The receiver may ask for a pause between consecutive frames (STmin). isotp.c counts it from the
 * moment it hands out a frame. That frame may still wait for the bus, so count again from the moment
 * it is seen to be out. One tick more, because n ticks can be almost one tick short of n ms. */
static bool must_pause(chipcan_link_t *l, uint32_t now) {
    const isotp_t *tp = &l->tp;
    if (isotp_tx_state(tp) != ISOTP_TX_SEND_CF || tp->tx_stmin_ms == 0U || tp->fc_pending) {
        return false; /* no pause asked for, or a flow control goes first */
    }
    if (l->sent) {
        if (!chipcan_idle()) {
            return true;
        }
        l->sent = false;
        l->gap = true;
        l->gap_from = now;
    }
    l->gap = l->gap && now - l->gap_from <= tp->tx_stmin_ms;
    return l->gap;
}

bool chipcan_poll(chipcan_link_t *l, uint32_t (*now_ms)(void)) {
    bool moved = false;
    can_frame_t f;
    for (unsigned i = 0; i < CHIPCAN_RX_FRAMES && chipcan_recv(&f) == CL_OK; i++) {
        (void)isotp_on_frame(&l->tp, &f, now_ms());
        moved = true;
    }
    if (!l->has_waiting && !must_pause(l, now_ms())) {
        l->has_waiting = isotp_poll(&l->tp, now_ms(), &l->waiting) == CL_OK;
    }
    if (l->has_waiting && chipcan_send(&l->waiting) != CL_ERR_BUSY) {
        l->has_waiting = false;
        l->sent = true;
        moved = true;
    }
    return moved;
}
