/* SPDX-License-Identifier: Apache-2.0
 * Presses every button in turn, moves sticks and triggers, and tells what rumble arrives. PLAIN=1 in the environment picks
 * the mode for phones. */
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <stdlib.h>
#include "../../src/rumble.h"
#include "../../src/usb.h"

void rumble_from_host(uint8_t left, uint8_t right, uint32_t delay, uint32_t time, uint32_t repeats)
{
	printk("rumble %u %u\n", left, right);
}

void rumble_plain(const struct pad_rumble *r)
{
	printk("rumble strong %u weak %u for %u ms\n", r->strong, r->weak, r->time * 10);
}

int main(void)
{
	struct pad_state s = { 0 };

	printk("start: %d\n", usb_start(getenv("PLAIN") != NULL));
	for (uint32_t t = 0;; t++) {
		uint32_t step = t / 200 % (BTN_COUNT + 5); /* 200 ms each, half of it pressed */
		bool down = t % 200 < 100;

		s = (struct pad_state){ 0 };
		if (step < BTN_COUNT) {
			s.buttons = down << step;
		} else if (step < BTN_COUNT + 4) {
			s.stick[(step - BTN_COUNT) / 2][(step - BTN_COUNT) % 2] = down ? 32767 : -32768;
		} else {
			s.trigger[down] = 1023;
		}
		usb_send(&s);
		k_msleep(1);
	}
}
