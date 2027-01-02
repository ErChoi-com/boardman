/* SPDX-License-Identifier: Apache-2.0 */
#include "report.h"
#include <string.h>

static void put16(uint8_t *to, uint16_t v)
{
	to[0] = v;
	to[1] = v >> 8;
}

static uint8_t hat(uint16_t b)
{
	static const uint8_t table[3][3] = { /* [up, middle, down][left, middle, right] */
		{ PAD_HAT_UP_LEFT, PAD_HAT_UP, PAD_HAT_UP_RIGHT },
		{ PAD_HAT_LEFT, PAD_HAT_NONE, PAD_HAT_RIGHT },
		{ PAD_HAT_DOWN_LEFT, PAD_HAT_DOWN, PAD_HAT_DOWN_RIGHT },
	};

	return table[1 + HELD(b, BTN_DOWN) - HELD(b, BTN_UP)][1 + HELD(b, BTN_RIGHT) - HELD(b, BTN_LEFT)];
}

void report_plain(const struct pad_state *s, struct pad_in *to)
{
	static const uint16_t bit[] = {
		[BTN_A] = PAD_A, [BTN_B] = PAD_B, [BTN_X] = PAD_X, [BTN_Y] = PAD_Y, [BTN_L] = PAD_L, [BTN_R] = PAD_R,
		[BTN_SELECT] = PAD_SELECT, [BTN_START] = PAD_START, [BTN_HOME] = PAD_HOME,
		[BTN_LS] = PAD_LEFT_STICK, [BTN_RS] = PAD_RIGHT_STICK,
	};

	to->left_x = s->stick[LEFT][X] + PAD_STICK_CENTRE;
	to->left_y = s->stick[LEFT][Y] + PAD_STICK_CENTRE;
	to->right_x = s->stick[RIGHT][X] + PAD_STICK_CENTRE;
	to->right_y = s->stick[RIGHT][Y] + PAD_STICK_CENTRE;
	to->left_trigger = s->trigger[LEFT];
	to->right_trigger = s->trigger[RIGHT];
	to->hat = hat(s->buttons);
	to->buttons = 0;
	for (int i = 0; i <= BTN_RS; i++) {
		if (HELD(s->buttons, i)) {
			to->buttons |= bit[i];
		}
	}
}

/* For both protocols below: [button] = { byte, bit } */
struct place { uint8_t byte, bit; };

static void put_buttons(const struct place where[BTN_COUNT], uint16_t buttons, uint8_t *to)
{
	for (int i = 0; i < BTN_COUNT; i++) {
		to[where[i].byte] |= HELD(buttons, i) << where[i].bit;
	}
}

void report_xinput(const struct pad_state *s, uint8_t to[XINPUT_LEN])
{
	static const struct place where[BTN_COUNT] = {
		[BTN_UP] = { 2, 0 }, [BTN_DOWN] = { 2, 1 }, [BTN_LEFT] = { 2, 2 }, [BTN_RIGHT] = { 2, 3 },
		[BTN_START] = { 2, 4 }, [BTN_SELECT] = { 2, 5 }, [BTN_LS] = { 2, 6 }, [BTN_RS] = { 2, 7 },
		[BTN_L] = { 3, 0 }, [BTN_R] = { 3, 1 }, [BTN_HOME] = { 3, 2 },
		[BTN_A] = { 3, 4 }, [BTN_B] = { 3, 5 }, [BTN_X] = { 3, 6 }, [BTN_Y] = { 3, 7 },
	};

	memset(to, 0, XINPUT_LEN);
	to[1] = XINPUT_LEN;
	put_buttons(where, s->buttons, to);
	for (int side = 0; side < 2; side++) {
		to[4 + side] = s->trigger[side] >> 2;
		put16(&to[6 + 4 * side], s->stick[side][X]);
		put16(&to[8 + 4 * side], ~s->stick[side][Y]); /* up is positive here */
	}
}

void report_sinput(const struct pad_state *s, const struct motion *m, uint8_t battery, uint8_t to[SINPUT_LEN])
{
	static const struct place where[BTN_COUNT] = {
		[BTN_A] = { 2, 0 }, [BTN_B] = { 2, 1 }, [BTN_X] = { 2, 2 }, [BTN_Y] = { 2, 3 },
		[BTN_UP] = { 2, 4 }, [BTN_DOWN] = { 2, 5 }, [BTN_LEFT] = { 2, 6 }, [BTN_RIGHT] = { 2, 7 },
		[BTN_LS] = { 3, 0 }, [BTN_RS] = { 3, 1 }, [BTN_L] = { 3, 2 }, [BTN_R] = { 3, 3 },
		[BTN_START] = { 4, 0 }, [BTN_SELECT] = { 4, 1 }, [BTN_HOME] = { 4, 2 },
	};

	memset(to, 0, SINPUT_LEN);
	to[0] = 4; /* runs on its battery */
	to[1] = battery;
	put_buttons(where, s->buttons, to);
	for (int side = 0; side < 2; side++) {
		put16(&to[6 + 4 * side], s->stick[side][X]);
		put16(&to[8 + 4 * side], s->stick[side][Y]);
		put16(&to[14 + 2 * side], s->trigger[side] * 65535 / 1023 - 32768);
	}
	put16(&to[18], m->us);
	put16(&to[20], m->us >> 16);
	for (int a = 0; a < 3; a++) {
		put16(&to[22 + 2 * a], m->accel[a]);
		put16(&to[28 + 2 * a], m->turn[a]);
	}
}

void sinput_features(bool has_motion, uint16_t interval_us, const uint8_t serial[6], uint8_t to[SINPUT_LEN])
{
	memset(to, 0, SINPUT_LEN);
	to[0] = SINPUT_FEATURES;
	put16(&to[1], 1);                       /* protocol version */
	to[3] = 0xF1 | (has_motion ? 0x0C : 0); /* rumble, two sticks, two triggers; acceleration and turning */
	to[5] = 1;                              /* an ordinary gamepad */
	to[6] = 1 << 5;                         /* A below, B right, X left, Y on top */
	put16(&to[7], interval_us);
	put16(&to[9], SINPUT_ACCEL_RANGE);
	put16(&to[11], SINPUT_TURN_RANGE);
	to[13] = 0xFF; /* the buttons it has, same places as in report_sinput */
	to[14] = 0x0F;
	to[15] = 0x07;
	memcpy(&to[19], serial, 6);
}

/* Given by the protocol: HandHeldLegend/SINPUT-LIB-HID. Hosts expect exactly this. */
const uint8_t sinput_report_map[139] = {
	0x05, 0x01, 0x09, 0x05, 0xA1, 0x01, 0x85, 0x01, 0x06, 0x00, 0xFF, 0x09, 0x01, 0x15, 0x00, 0x25,
	0xFF, 0x75, 0x08, 0x95, 0x02, 0x81, 0x02, 0x05, 0x09, 0x19, 0x01, 0x29, 0x20, 0x15, 0x00, 0x25,
	0x01, 0x75, 0x01, 0x95, 0x20, 0x81, 0x02, 0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x09, 0x32, 0x09,
	0x35, 0x09, 0x33, 0x09, 0x34, 0x16, 0x00, 0x80, 0x26, 0xFF, 0x7F, 0x75, 0x10, 0x95, 0x06, 0x81,
	0x02, 0x06, 0x00, 0xFF, 0x09, 0x20, 0x15, 0x00, 0x26, 0xFF, 0xFF, 0x75, 0x20, 0x95, 0x01, 0x81,
	0x02, 0x09, 0x21, 0x16, 0x00, 0x80, 0x26, 0xFF, 0x7F, 0x75, 0x10, 0x95, 0x06, 0x81, 0x02, 0x09,
	0x22, 0x15, 0x00, 0x26, 0xFF, 0x00, 0x75, 0x08, 0x95, 0x1D, 0x81, 0x02, 0x85, 0x02, 0x09, 0x23,
	0x15, 0x00, 0x26, 0xFF, 0x00, 0x75, 0x08, 0x95, 0x3F, 0x81, 0x02, 0x85, 0x03, 0x09, 0x24, 0x15,
	0x00, 0x26, 0xFF, 0x00, 0x75, 0x08, 0x95, 0x2F, 0x91, 0x02, 0xC0,
};
