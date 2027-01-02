/* SPDX-License-Identifier: Apache-2.0
 *
 * The gamepad's HID description and its two reports. Nothing in here depends on a chip or an operating system:
 * the test board and the finished gamepad use this same file.
 *
 * After ANY change to pad_report_map[], remove the gamepad from every phone and computer and pair it again.
 * They remember the old description.
 */
#ifndef PAD_REPORT_H
#define PAD_REPORT_H

#include <stdint.h>

#define PAD_NAME "Boardman Pad"
#define PAD_APPEARANCE 964 /* 0x03C4, gamepad */

/* Who made it. 0x1209/0x0001 is the pid.codes number for private tests only. Ask pid.codes for a number of its own
   before a gamepad leaves the house. */
#define PAD_VENDOR_SOURCE 0x02 /* the vendor number is a USB one */
#define PAD_VENDOR_ID 0x1209
#define PAD_PRODUCT_ID 0x0001
#define PAD_VERSION 0x0100 /* 1.0.0 */

#define PAD_REPORT_IN 1     /* gamepad to host: struct pad_in */
#define PAD_REPORT_RUMBLE 3 /* host to gamepad: struct pad_rumble */

/* struct pad_in, buttons */
#define PAD_A (1u << 0)
#define PAD_B (1u << 1)
#define PAD_X (1u << 3)
#define PAD_Y (1u << 4)
#define PAD_L (1u << 6)
#define PAD_R (1u << 7)
#define PAD_L2_CLICK (1u << 8) /* left at 0: the triggers are axes */
#define PAD_R2_CLICK (1u << 9) /* left at 0 */
#define PAD_SELECT (1u << 10)
#define PAD_START (1u << 11)
#define PAD_HOME (1u << 12)
#define PAD_LEFT_STICK (1u << 13)
#define PAD_RIGHT_STICK (1u << 14)

#define PAD_STICK_CENTRE 32768 /* 0 is left or up, 65535 is right or down */
#define PAD_TRIGGER_MAX 1023   /* 0 is released */

/* struct pad_in, hat. 0 is released, then clockwise from up in steps of 45 degrees. */
enum pad_hat {
	PAD_HAT_NONE, PAD_HAT_UP, PAD_HAT_UP_RIGHT, PAD_HAT_RIGHT, PAD_HAT_DOWN_RIGHT,
	PAD_HAT_DOWN, PAD_HAT_DOWN_LEFT, PAD_HAT_LEFT, PAD_HAT_UP_LEFT
};

/* All numbers are little endian. Over Bluetooth LE the report number isn't part of the data. */
struct __attribute__((packed)) pad_in {
	uint16_t left_x, left_y, right_x, right_y;
	uint16_t left_trigger, right_trigger; /* 10 bits used */
	uint8_t hat;                          /* 4 bits used */
	uint16_t buttons;                     /* 15 bits used */
};

#define PAD_IN_REST { PAD_STICK_CENTRE, PAD_STICK_CENTRE, PAD_STICK_CENTRE, PAD_STICK_CENTRE, 0, 0, PAD_HAT_NONE, 0 }

/* struct pad_rumble, which: the motors that this message sets */
#define PAD_MOTOR_WEAK (1u << 0)
#define PAD_MOTOR_STRONG (1u << 1)
#define PAD_MOTOR_RIGHT_TRIGGER (1u << 2)
#define PAD_MOTOR_LEFT_TRIGGER (1u << 3)

struct __attribute__((packed)) pad_rumble {
	uint8_t which;                                        /* 4 bits used */
	uint8_t left_trigger, right_trigger, strong, weak;    /* 0 to 100 */
	uint8_t time, delay;                                  /* in 10 ms: delay first, then time */
	uint8_t repeats;                                      /* this many times more */
};

static const uint8_t pad_report_map[] = {
	0x05, 0x01,                   /* page: Generic Desktop */
	0x09, 0x05,                   /* this is a Game Pad */
	0xA1, 0x01,
	0x85, PAD_REPORT_IN,

	/* sticks: 4 numbers of 16 bits, 0 to 65535 */
	0x09, 0x30,                   /* X  left stick, across */
	0x09, 0x31,                   /* Y  left stick, up and down */
	0x09, 0x32,                   /* Z  right stick, across */
	0x09, 0x35,                   /* Rz right stick, up and down */
	0x15, 0x00,
	0x27, 0xFF, 0xFF, 0x00, 0x00, /* 4 bytes, because 2 bytes would read as -1 */
	0x75, 0x10,
	0x95, 0x04,
	0x81, 0x02,

	/* left trigger, then right trigger: 10 bits, 0 to 1023, each followed by 6 empty bits */
	0x05, 0x02,                   /* page: Simulation Controls */
	0x26, 0xFF, 0x03,
	0x95, 0x01,
	0x09, 0xC5,                   /* Brake: left trigger */
	0x75, 0x0A,
	0x81, 0x02,
	0x75, 0x06,
	0x81, 0x03,
	0x09, 0xC4,                   /* Accelerator: right trigger */
	0x75, 0x0A,
	0x81, 0x02,
	0x75, 0x06,
	0x81, 0x03,

	/* d-pad: 4 bits, 1 to 8 is 0 to 315 degrees, 0 is "not pressed"; 4 empty bits */
	0x05, 0x01,                   /* page: Generic Desktop */
	0x09, 0x39,                   /* Hat switch */
	0x15, 0x01,
	0x25, 0x08,
	0x35, 0x00,
	0x46, 0x3B, 0x01,             /* 315 */
	0x65, 0x14,                   /* degrees */
	0x75, 0x04,
	0x81, 0x42,                   /* a number outside 1 to 8 means "nothing" */
	0x45, 0x00,
	0x65, 0x00,
	0x81, 0x03,

	/* 15 buttons of 1 bit, 1 empty bit */
	0x05, 0x09,                   /* page: Button */
	0x19, 0x01,
	0x29, 0x0F,
	0x15, 0x00,
	0x25, 0x01,
	0x75, 0x01,
	0x95, 0x0F,
	0x81, 0x02,
	0x95, 0x01,
	0x81, 0x03,

	/* rumble, host to gamepad */
	0x05, 0x0F,                   /* page: Physical Input Device */
	0x09, 0x21,                   /* Set Effect report */
	0x85, PAD_REPORT_RUMBLE,
	0xA1, 0x02,
	0x09, 0x97,                   /* which motors: 4 bits, 4 empty bits */
	0x75, 0x04,
	0x91, 0x02,
	0x91, 0x03,
	0x09, 0x70,                   /* strength: left trigger, right trigger, strong, weak: 0 to 100 */
	0x25, 0x64,
	0x75, 0x08,
	0x95, 0x04,
	0x91, 0x02,
	0x09, 0x50,                   /* time, in 10 ms */
	0x66, 0x01, 0x10,             /* seconds, */
	0x55, 0x0E,                   /* times 10 to the power -2 */
	0x26, 0xFF, 0x00,
	0x95, 0x01,
	0x91, 0x02,
	0x09, 0xA7,                   /* delay before it, in 10 ms */
	0x91, 0x02,
	0x65, 0x00,
	0x55, 0x00,
	0x09, 0x7C,                   /* how many times more */
	0x91, 0x02,
	0xC0,
	0xC0,
};

_Static_assert(sizeof(struct pad_in) == 15, "input report is 15 bytes");
_Static_assert(sizeof(struct pad_rumble) == 8, "rumble report is 8 bytes");

#endif
