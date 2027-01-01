/* SPDX-License-Identifier: Apache-2.0
 *
 * The gamepad's thinking: buttons, sticks, triggers, battery, rumble. No hardware and no Zephyr in here,
 * so test/test_logic.c runs it on any computer.
 */
#ifndef LOGIC_H
#define LOGIC_H

#include <stdbool.h>
#include <stdint.h>

/* ---- buttons ---- */

/* Bit numbers. Same order as BUTTONS in pins_to_overlay.py. */
enum button {
	BTN_A, BTN_B, BTN_X, BTN_Y, BTN_L, BTN_R, BTN_SELECT, BTN_START, BTN_HOME, BTN_LS, BTN_RS,
	BTN_UP, BTN_DOWN, BTN_LEFT, BTN_RIGHT, BTN_COUNT
};
#define HELD(buttons, b) (((buttons) >> (b)) & 1u)

#define BOUNCE_MS 5

struct buttons {
	uint16_t down;
	uint32_t changed[BTN_COUNT]; /* ms */
};
void buttons_start(struct buttons *b, uint16_t raw, uint32_t now);
/* The first edge counts at once, then the contact may bounce for 5 ms without being looked at. Gives what is down. */
uint16_t buttons_step(struct buttons *b, uint16_t raw, uint32_t now);

/* ---- what the readings mean: 14 bits for 3.6 V, but everything hangs on the sensors' supply, about 3.3 V ---- */

#define ADC_MAX 16383
#define SUPPLY_READS 15018.0f /* 3.3 V */

/* Each of two readings tells of two buttons, by how far they pull it down from the supply: none 1.00, the stick's press 0.60,
 * SELECT (or START) 0.34, both 0.28. With neither pressed it is the supply itself. */
enum { PRESS = 1, FRONT = 2 };
struct supply {
	float reads; /* 0: nothing known yet */
};
/* Gives the buttons held, as bits of enum button. */
uint16_t pairs_step(struct supply *s, uint16_t left, uint16_t right);
/* A reading as a part of the supply: 16383 is all of it. So a sagging supply moves no stick. */
uint16_t of_supply(const struct supply *s, uint16_t reading);

/* ---- sticks and triggers, once a millisecond, as parts of the supply ---- */

#define DEAD_ZONE 0.03f /* of the way from the centre to the edge */
#define EDGE 0.95f      /* from here on it's full deflection */

enum { LEFT, RIGHT };
enum { X, Y };

/* What is kept in flash. All zero: nothing learned yet. */
struct stick_cal {
	uint16_t centre[2], home[2]; /* home: the first centre ever, to see it wander */
	uint16_t reach[2][2];        /* [X, Y][below, above the centre] */
	uint16_t turned;             /* which way the module lies, TURN_... */
};
struct trigger_cal {
	uint16_t rest;
	int16_t span; /* from rest to fully pulled; below zero when the reading falls */
};
struct calibration {
	struct stick_cal stick[2];
	struct trigger_cal trigger[2];
};

/* One analog input: the mean of the last two readings, and small trembling held back. */
struct input {
	float last, held;
	float slow;     /* follows slowly, to see whether it is still */
	uint16_t still; /* ms */
	float part;     /* of a whole step, while its centre follows it */
};

/* The module's two readings, as the player sees them. */
enum {
	TURN_TAUGHT = 1, /* the player has shown it. Otherwise it's TURN_GUESS */
	TURN_SWAPPED = 2, /* the module's Y is the player's X */
	TURN_X = 4, TURN_Y = 8, /* to the right, downwards: the reading falls */
};

/* The player shows right, lets go, then shows up. */
enum lesson { NO_LESSON, SHOW_RIGHT, LET_GO, SHOW_UP };

struct stick {
	struct stick_cal cal;
	enum lesson lesson; /* set it to SHOW_RIGHT to start one; while it lasts the stick reads as centred */
	uint16_t shown;     /* ms */
	struct input in[2];
	bool wandered; /* the centre went far from home, or the stick rests far from its centre */
};

struct trigger {
	struct trigger_cal cal;
	struct input in;
};

/* What the readings looked like while the gamepad started. */
struct first_look {
	uint16_t mean, spread;
};

void stick_start(struct stick *s, const struct stick_cal *kept, const struct first_look look[2]);
/* raw: the module's own two readings. out: seen from the front, -32768 to 32767, right and down are positive. */
void stick_step(struct stick *s, const uint16_t raw[2], int16_t out[2]);

void trigger_start(struct trigger *t, const struct trigger_cal *kept, struct first_look look);
uint16_t trigger_step(struct trigger *t, uint16_t raw); /* 0 to 1023 */

/* true when it is worth another write to flash */
bool calibration_differs(const struct calibration *a, const struct calibration *b);

/* ---- battery ---- */

#define BATTERY_LOW_PERCENT 15
#define BATTERY_RUMBLE_MV 3400
#define BATTERY_OFF_MV 3200
#define BATTERY_FULL_MV 4150 /* the charger has all but finished */

uint8_t battery_percent(uint32_t mv);

/* ---- rumble ---- */

#define MOTOR_MV 3000       /* what the motors are made for */
#define KICK_MS 40          /* full power to get going */
#define RUMBLE_MAX_MS 2200  /* stop after this without a new message. SDL repeats its own every 2000 ms */

struct rumble {
	uint8_t level[2]; /* left is the strong one. 0 to 255 */
	uint32_t from, delay, time, repeats;
	uint32_t on_since[2];
	bool on[2];
};
/* delay, then time, repeats more times. time 0: until the next message, which still ends at RUMBLE_MAX_MS. */
void rumble_set(struct rumble *r, uint8_t left, uint8_t right, uint32_t delay, uint32_t time, uint32_t repeats, uint32_t now);
/* duty in thousandths for both motors, which hang on the battery. On it alone they rest once it is low. */
void rumble_step(struct rumble *r, uint32_t battery_mv, bool alone, uint32_t now, uint16_t duty[2]);

#endif
