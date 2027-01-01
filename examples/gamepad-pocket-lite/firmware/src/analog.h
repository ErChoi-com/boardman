/* SPDX-License-Identifier: Apache-2.0 */
#ifndef ANALOG_H
#define ANALOG_H
#include <stdint.h>

/* Same order as MUXED in pins_to_overlay.py. The last two are not sticks or triggers: each tells of two buttons. */
enum { IN_LX, IN_LY, IN_RX, IN_RY, IN_LT, IN_RT, IN_PAIR_L, IN_PAIR_R, IN_COUNT };

void analog_start(void);
/* All eight, one after the other through the switch chip: 14 bits, 0 to 16383 for 0 to 3.6 V. Takes about 0.4 ms, the processor is free for most of it. */
void analog_read(uint16_t v[IN_COUNT]);
uint32_t analog_battery_mv(void);
void analog_stop(void); /* no voltage on the switch chip's inputs once its supply goes */
#endif
