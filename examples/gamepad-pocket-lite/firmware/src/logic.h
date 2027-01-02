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

/* ---- what each button does: its own job, another button's, or quick-fire ---- */

#define TURBO_MS 32      /* so long down, so long up: 15 presses a second, each long enough for any host to see */
#define KEYS_HOLD_MS 800 /* while changing: a button held this long switches its quick-fire */
#define KEYS_WAIT_MS 15000

/* What is kept in flash. */
struct keys {
	uint8_t acts_as[BTN_COUNT]; /* an enum button. HOME always is HOME, and nothing else can be */
	uint16_t turbo;             /* bits of enum button: the buttons you press, not what they act as */
};
void keys_default(struct keys *k);
/* False, and everything back to normal, when what came from flash makes no sense. */
bool keys_check(struct keys *k);

/* Changing them: tap a button, then the one it should act as. Or hold a button: quick-fire on, or off again.
 * Tapping a button twice gives it its own job back. HOME, or 15 s of nothing, leaves all as it was. */
enum keys_change { KEYS_IDLE, KEYS_FIRST, KEYS_SECOND, KEYS_LET_GO };
struct keymap {
	struct keys keys;
	enum keys_change step;
	uint8_t first;        /* the button to change */
	uint16_t was, seen;   /* seen: pressed since the change began */
	uint32_t since;       /* ms: the last thing that happened */
	uint32_t pressed[BTN_COUNT];
};
void keys_change_start(struct keymap *m, uint16_t down, uint32_t now);
/* The buttons for the host. down: the buttons really held. *changed: worth a write to flash. */
uint16_t keys_step(struct keymap *m, uint16_t down, uint32_t now, bool *changed);

/* ---- HOME held, alone or with another button ---- */

#define HOLD_MS 3000
#define SURELY_MS 10000 /* off, whatever else is down: a button may be stuck */

enum wish { NO_WISH, WISH_OFF, WISH_PAIR, WISH_KEYS };
struct home {
	uint32_t since, down_since;
	uint16_t with; /* the other buttons held */
	bool done;
	bool early;    /* held since before the gamepad was switched on */
	bool chord;    /* something else was pressed with it since it went down: letting that go doesn't mean "off" */
};
/* What is held while the gamepad is switched on says nothing until it changes. */
void home_start(struct home *h, uint16_t held);
/* Alone: off. With START alone: pair a new host. With SELECT alone: change the buttons. Once for each time it is held.
 * Ten seconds, with anything: off. */
enum wish home_step(struct home *h, uint16_t down, uint32_t now);

/* ---- what the readings mean: 14 bits for 3.6 V, but everything hangs on the sensors' supply, about 3.3 V ---- */

#define ADC_MAX 16383
#define SUPPLY_READS 15018.0f /* 3.3 V */

/* Each of two readings tells of two buttons, by how far they pull it down from the supply: none 1.00, the stick's press 0.60,
 * SELECT (or START) 0.34, both 0.28. With neither pressed it is the supply itself. */
enum { PRESS = 1, FRONT = 2 };
struct supply {
	float reads; /* 0: nothing known yet */
	uint8_t last[2], sure[2];
};
/* Gives the buttons held, as bits of enum button. A change counts at the second look that shows it: a contact that closes in the middle of
 * a reading gives something between two buttons. */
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
#define LESSON_MS 60000 /* then the stick goes on as before */

struct stick {
	struct stick_cal cal;
	enum lesson lesson; /* set it to SHOW_RIGHT to start one; while it lasts the stick reads as centred */
	uint16_t shown;     /* ms */
	uint16_t learning;  /* what the lesson found so far; it counts only when the lesson is over */
	uint32_t taking;    /* ms: how long the lesson has lasted */
	struct input in[2];
	bool wandered; /* the centre went far from home, or the stick rests far from its centre */
};

struct trigger {
	struct trigger_cal cal;
	struct input in;
	bool returned; /* it has been let go after a pull, so its rest is known to be one */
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

/* False, and nothing learned, when what came from flash can't be true. */
bool calibration_check(struct calibration *c);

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
/* delay, then time, repeats more times. time 0: until the next message, which still ends at RUMBLE_MAX_MS.
 * RUMBLE_STAYS: an Xbox gamepad on a cable keeps on until it is told otherwise; here for five minutes at most. */
#define RUMBLE_STAYS (5 * 60 * 1000)
void rumble_set(struct rumble *r, uint8_t left, uint8_t right, uint32_t delay, uint32_t time, uint32_t repeats, uint32_t now);
/* duty in thousandths for both motors, which hang on the battery. On it alone they rest once it is low. */
void rumble_step(struct rumble *r, uint32_t battery_mv, bool alone, uint32_t now, uint16_t duty[2]);

#endif
