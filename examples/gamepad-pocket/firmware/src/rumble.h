/* SPDX-License-Identifier: Apache-2.0
 * Written in main.c, called by the Bluetooth and the cable side on their own threads. */
#ifndef RUMBLE_H
#define RUMBLE_H
#include "pad_report.h"

/* left is the strong motor; 0 to 255; times in ms, see rumble_set() */
void rumble_from_host(uint8_t left, uint8_t right, uint32_t delay, uint32_t time, uint32_t repeats);
void rumble_plain(const struct pad_rumble *r);
#endif
