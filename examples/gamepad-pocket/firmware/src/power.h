/* SPDX-License-Identifier: Apache-2.0 */
#ifndef POWER_H
#define POWER_H
#include <stdbool.h>
#include <stdint.h>

void power_start(void);           /* light, motors, watchdog, sensors' supply */
void power_alive(void);           /* the watchdog restarts the gamepad after 2 s without this */
bool power_cable(void);           /* 5 V on the USB plug */
int power_chip_celsius(void);
void power_charge(bool allow);
void power_led(bool on);
void power_motors(const uint16_t duty[2]); /* thousandths: left, right */
/* Everything dark. Only HOME or the cable wakes it, and it starts from the beginning. */
void power_off(void) __attribute__((noreturn));
void power_update(void) __attribute__((noreturn)); /* restart as a drive for a new program */
#endif
