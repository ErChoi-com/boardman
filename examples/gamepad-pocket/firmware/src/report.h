/* SPDX-License-Identifier: Apache-2.0
 *
 * The gamepad's state, and the three ways to say it to a host. No hardware in here either.
 */
#ifndef REPORT_H
#define REPORT_H

#include "logic.h"
#include "pad_report.h"

struct pad_state {
	uint16_t buttons;     /* bits of enum button */
	int16_t stick[2][2];  /* [LEFT, RIGHT][X, Y]: right and down are positive */
	uint16_t trigger[2];  /* 0 to 1023 */
};

struct motion {
	uint32_t us; /* when */
	int16_t accel[3], turn[3];
};

/* The plain gamepad: pad_report.h. Bluetooth's standard mode, and the cable's mode for phones. */
void report_plain(const struct pad_state *s, struct pad_in *to);

/* The cable's normal mode: what an Xbox 360 pad sends, 20 bytes. */
#define XINPUT_LEN 20
void report_xinput(const struct pad_state *s, uint8_t to[XINPUT_LEN]);

/* SInput, the open protocol of Steam and SDL 3.4 (docs.handheldlegend.com/s/sinput). Lengths without the report number. */
#define SINPUT_VENDOR_ID 0x2E8A
#define SINPUT_PRODUCT_ID 0x10C6
#define SINPUT_REPORT_IN 1     /* the gamepad's state */
#define SINPUT_REPORT_ANSWER 2 /* answers to questions */
#define SINPUT_REPORT_ASK 3    /* host to gamepad */
#define SINPUT_LEN 63
#define SINPUT_ASK_LEN 47
#define SINPUT_RUMBLE 1
#define SINPUT_FEATURES 2
#define SINPUT_TURN_RANGE 2294 /* degrees a second at 32768: the LSM6DSO gives 70 thousandths a step */
#define SINPUT_ACCEL_RANGE 8   /* g at 32768 */
extern const uint8_t sinput_report_map[139];
void report_sinput(const struct pad_state *s, const struct motion *m, uint8_t battery_percent, uint8_t to[SINPUT_LEN]);
void sinput_features(bool has_motion, uint16_t interval_us, const uint8_t serial[6], uint8_t to[SINPUT_LEN]);

#endif
