/* SPDX-License-Identifier: Apache-2.0 */
#ifndef BLE_H
#define BLE_H
#include "report.h"
#include "rumble.h"

/* Once, after that the settings are loaded too. sinput: the mode for Steam and SDL. has_motion: only for SInput. */
int ble_start(bool sinput, bool has_motion);
void ble_run(bool on);         /* off while the cable is in use */
bool ble_listening(void);      /* a host is connected and listens */
bool ble_open(void);           /* a new host may pair now */
void ble_pair_new(void);
void ble_battery(uint8_t percent);

/* Now is the moment to hand over the newest state: it will just catch the radio's next turn. */
bool ble_now(void);
/* report: struct pad_in or SINPUT_LEN bytes, as the mode is. Goes out only if it differs from the last one. */
void ble_send(const void *report);

#endif
