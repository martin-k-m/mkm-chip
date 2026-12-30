/* Driver for the CAN node of fpga/soc_can.v. The registers are described in can/rtl/can_regs.v.
 *
 * It speaks the frame type and the status codes of mkm-can, so mkm-can's ISO-TP code runs on it
 * as it is. A received frame interrupts the program, and the handler puts it in a ring buffer in RAM.
 * So the program may be busy for a while: 64 frames fit there, and 16 more in the hardware.
 * chipcan_init sets mtvec and switches interrupts on. Every other trap still ends in crt0.S,
 * also if the stack pointer is broken. The driver uses mscratch, so the program must not.
 * With -DCHIPCAN_POLL there is no interrupt, only the 16 places, and the program must call often enough.
 * That is what the driver did before. tools/soc_can.py late compares the two. */
#ifndef CHIPCAN_H
#define CHIPCAN_H

#include "canlite/can.h"
#include "canlite/isotp.h"

#define CHIPCAN_RX_FRAMES 16U /* in the hardware */
#define CHIPCAN_RING 64U      /* in RAM. A power of 2 */

/* 500 kbit/s from 12 MHz: 24 quanta of one clock, 1 + 18 + 5, sample at 79 %, SJW 4. */
#define CHIPCAN_500K 0x03041100U

/* Reset the node, forget all frames, set the bit timing (SETUP without ENABLE) and switch it on. */
void chipcan_init(uint32_t timing);
/* CL_OK: the hardware has the frame and repeats it until it is out, also after a bus-off.
 * CL_ERR_BUSY: two frames wait already, try again. CL_ERR_RANGE: not a classic CAN frame. */
cl_status_t chipcan_send(const can_frame_t *f);
/* The oldest received frame, or CL_AGAIN. */
cl_status_t chipcan_recv(can_frame_t *f);
/* Every frame is out and was acknowledged. */
bool chipcan_idle(void);
/* A frame was lost because there was no room for it. Asking clears it. */
bool chipcan_lost(void);
/* True if the node is bus-off. Asks it to come back, which takes 128 x 11 idle bits. */
bool chipcan_recover(void);
/* Transmit counter in bits 8 to 0, receive counter in 23 to 16, last error in 26 to 24. */
uint32_t chipcan_errors(void);

/* ISO-TP on top. One link per node. */
typedef struct {
    isotp_t tp;
    can_frame_t waiting; /* came out of isotp_poll, but the hardware had no room */
    bool has_waiting;
    bool sent;           /* a frame was given to the hardware and was not yet seen to be out */
    bool gap;            /* the pause that the receiver asked for runs since gap_from */
    uint32_t gap_from;
} chipcan_link_t;

/* Move all frames that can move, then return. True if something moved. `now_ms` reads the clock. */
bool chipcan_poll(chipcan_link_t *l, uint32_t (*now_ms)(void));

#endif
