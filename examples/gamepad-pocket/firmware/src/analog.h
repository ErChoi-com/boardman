/* SPDX-License-Identifier: Apache-2.0 */
#ifndef ANALOG_H
#define ANALOG_H
#include <stdint.h>

/* Same order as ANALOG in pins_to_overlay.py. The battery is measured on its own, see below. */
enum { IN_LX, IN_LY, IN_RX, IN_RY, IN_LT, IN_RT, IN_COUNT, IN_BATTERY = IN_COUNT };

void analog_start(void);
/* All six, 14 bits, 0 to 16383 for 0 to 1.8 V. Takes about 0.25 ms, in which the processor is free. */
void analog_read(uint16_t v[IN_COUNT]);
uint32_t analog_battery_mv(void);
#endif
