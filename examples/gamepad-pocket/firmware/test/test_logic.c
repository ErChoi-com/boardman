/* SPDX-License-Identifier: Apache-2.0
 * Runs logic.c and report.c on any computer: sh test/run.sh */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/report.h"

static int bad, checks;
#define CHECK(what, ...) \
	do { checks++; if (!(what)) { bad++; printf("line %d: %s", __LINE__, #what); printf("  " __VA_ARGS__); printf("\n"); } } while (0)

/* ---- buttons ---- */

static void test_buttons(void)
{
	struct buttons b;

	buttons_start(&b, 0, 1000);
	/* a press at 1000 that bounces for 4 ms, a release at 1050 that bounces too */
	static const char trace[] = "1010111111";
	int edges = 0;
	uint16_t was = 0;

	for (uint32_t t = 1000; t < 1100; t++) {
		unsigned contact = t < 1010 ? trace[t - 1000] - '0' + 0u : t < 1050 ? 1 : t < 1054 ? (t & 1) : 0;
		uint16_t d = buttons_step(&b, contact << BTN_X, t);

		if (t == 1000) CHECK(d == 1 << BTN_X, "the first edge counts at once");
		if (t == 1050) CHECK(d == 0, "and so does letting go");
		edges += d != was;
		was = d;
	}
	CHECK(edges == 2, "%d edges", edges);

	/* a tap shorter than the quiet time isn't lost: it ends when that is over */
	buttons_start(&b, 0, 0);
	CHECK(buttons_step(&b, 1, 10) == 1);
	CHECK(buttons_step(&b, 0, 12) == 1);
	CHECK(buttons_step(&b, 0, 15) == 0);

	/* one button's bounce doesn't hold up another */
	buttons_start(&b, 0, UINT32_MAX - 2); /* and the clock may go round */
	CHECK(buttons_step(&b, 1, UINT32_MAX - 1) == 1);
	CHECK(buttons_step(&b, 1 << 14 | 1, UINT32_MAX) == (1 << 14 | 1));
	CHECK(buttons_step(&b, 1 << 14, 5) == 1 << 14);
}

/* ---- sticks ---- */

#define HALF 8192
static const struct stick_cal nothing;
static int noise; /* plus or minus so much */

static void raw_at(uint16_t raw[2], double x, double y, int cx, int cy, int reach)
{
	raw[X] = cx + x * reach + (noise ? rand() % (2 * noise + 1) - noise : 0);
	raw[Y] = cy + y * reach + (noise ? rand() % (2 * noise + 1) - noise : 0);
}

static void hold(struct stick *s, int side, double x, double y, int cx, int cy, int ms, int16_t out[2])
{
	uint16_t raw[2];

	while (ms--) {
		raw_at(raw, x, y, cx, cy, 6000);
		stick_step(s, side, raw, out);
	}
}

static void start_at(struct stick *s, int cx, int cy)
{
	struct first_look look[2] = { { cx, 10 }, { cy, 10 } };

	stick_start(s, &nothing, look);
}

static void test_sticks(void)
{
	struct stick s;
	int16_t o[2];

	/* how they are mounted. Module: right is +x, down is +y. The left one is turned 90 degrees clockwise. */
	start_at(&s, HALF, HALF);
	hold(&s, LEFT, 0, -1, HALF, HALF, 200, o);
	CHECK(o[X] > 32000 && o[Y] == 0, "left, module up is right: %d %d", o[X], o[Y]);
	hold(&s, LEFT, 1, 0, HALF, HALF, 200, o);
	CHECK(abs(o[X]) < 64 && o[Y] > 32000, "left, module right is down: %d %d", o[X], o[Y]);
	start_at(&s, HALF, HALF);
	hold(&s, RIGHT, 1, 0, HALF, HALF, 200, o);
	CHECK(o[X] < -32000 && o[Y] == 0, "right, module right is left: %d %d", o[X], o[Y]);
	hold(&s, RIGHT, 0, 1, HALF, HALF, 200, o);
	CHECK(abs(o[X]) < 64 && o[Y] < -32000, "right, module down is up: %d %d", o[X], o[Y]);

	/* off-centre stick, noise, round the edge: full deflection all the way round, nothing over it */
	noise = 8;
	start_at(&s, 7700, 8600);
	for (int turn = 0; turn < 3; turn++) {
		for (int a = 0; a < 3600; a++) {
			hold(&s, RIGHT, cos(a * M_PI / 1800), sin(a * M_PI / 1800), 7700, 8600, 1, o);
			if (turn == 2) {
				double r = hypot(o[X], o[Y]);

				CHECK(r > 32500 && r < 32769, "edge at %d: %.0f", a / 10, r);
			}
		}
	}

	/* at rest: exactly the centre, in spite of the noise */
	for (int i = 0; i < 2000; i++) {
		hold(&s, RIGHT, 0, 0, 7700, 8600, 1, o);
		CHECK(i < 3 || (o[X] == 0 && o[Y] == 0), "%d %d", o[X], o[Y]);
	}

	/* no jump at the dead zone's edge, never backwards */
	noise = 0;
	start_at(&s, HALF, HALF);
	hold(&s, RIGHT, -1, 0, HALF, HALF, 200, o);
	int was = 0, first = 0;

	for (int i = 0; i <= 6000; i++) {
		hold(&s, RIGHT, -i / 6000.0, 0, HALF, HALF, 2, o);
		CHECK(o[X] >= was && o[X] - was < 60, "at %d: %d after %d", i, o[X], was);
		first = !first && o[X] ? i : first;
		was = o[X];
	}
	CHECK(first > 170 && first < 200, "dead zone ends at %d of 6000", first);
	CHECK(was == 32767);

	/* never more than 1 ms late: half way after one reading, there after two */
	start_at(&s, HALF, HALF);
	hold(&s, RIGHT, -1, 0, HALF, HALF, 200, o);
	hold(&s, RIGHT, 0, 0, HALF, HALF, 200, o);
	hold(&s, RIGHT, -0.5, 0, HALF, HALF, 1, o);
	CHECK(o[X] > 7000, "after 1: %d", o[X]);
	hold(&s, RIGHT, -0.5, 0, HALF, HALF, 1, o);
	was = o[X];
	hold(&s, RIGHT, -0.5, 0, HALF, HALF, 50, o);
	CHECK(was > 15900 && abs(o[X] - was) < 100, "after 2: %d, in the end %d", was, o[X]);

	/* warmth moves the centre by 3 % in two minutes: it is followed */
	start_at(&s, HALF, HALF);
	noise = 6;
	for (int i = 0; i < 120000; i++) {
		hold(&s, LEFT, 0, 0, HALF + i * 180 / 120000, HALF, 1, o);
		CHECK(o[X] == 0 && o[Y] == 0);
	}
	CHECK(abs(s.cal.centre[X] - HALF - 180) < 25 && !s.wandered, "centre %d", s.cal.centre[X]);
	/* a worn stick: 12 % */
	for (int i = 0; i < 400000; i++) {
		hold(&s, LEFT, 0, 0, HALF + 180 + i * 540 / 400000, HALF, 1, o);
	}
	CHECK(s.wandered && o[Y] == 0, "centre %d", s.cal.centre[X]);

	/* a thumb that holds half way for 10 s is not a new centre */
	start_at(&s, HALF, HALF);
	hold(&s, RIGHT, -0.3, 0, HALF, HALF, 10000, o);
	CHECK(s.cal.centre[X] == HALF && !s.wandered);

	/* held aside while the gamepad starts: the centre from last time counts */
	struct stick_cal kept = { .centre = { 8000, 8100 }, .home = { 8000, 8100 }, .reach = { { 6000, 6000 }, { 6000, 6000 } } };
	struct first_look aside[2] = { { 12000, 10 }, { 8110, 10 } };

	stick_start(&s, &kept, aside);
	CHECK(s.cal.centre[X] == 8000 && s.cal.centre[Y] == 8110);
	struct first_look shaking[2] = { { 8100, 900 }, { 8110, 10 } };

	stick_start(&s, &kept, shaking);
	CHECK(s.cal.centre[X] == 8000);

	/* one wild reading doesn't spoil the range */
	noise = 0;
	stick_start(&s, &kept, (struct first_look[2]){ { 8000, 5 }, { 8100, 5 } });
	uint16_t wild[2] = { 16383, 8100 };

	stick_step(&s, RIGHT, wild, o);
	hold(&s, RIGHT, 0, 0, 8000, 8100, 5, o);
	CHECK(s.cal.reach[X][1] < 6100, "%d", s.cal.reach[X][1]);
}

/* ---- triggers ---- */

static uint16_t pull(struct trigger *t, double way, int rest, int end, int ms)
{
	uint16_t v = 0;

	while (ms--) {
		v = trigger_step(t, rest + way * (end - rest) + (noise ? rand() % (2 * noise + 1) - noise : 0));
	}
	return v;
}

static void test_triggers(void)
{
	static const int ends[2][2] = { { 8100, 12500 }, { 8300, 3000 } }; /* rising and falling */

	for (int k = 0; k < 2; k++) {
		int rest = ends[k][0], end = ends[k][1];
		struct trigger_cal none = { 0 };
		struct trigger t;

		noise = 6;
		trigger_start(&t, &none, (struct first_look){ rest, 12 });
		CHECK(pull(&t, 0, rest, end, 100) == 0);
		pull(&t, 1, rest, end, 100);
		CHECK(pull(&t, 1, rest, end, 5) == 1023);
		for (int i = 0; i < 500; i++) {
			CHECK(pull(&t, 0, rest, end, 1) == 0 || i < 3);
		}
		int was = -1;

		noise = 0;
		for (int i = 0; i <= 100; i++) {
			int v = pull(&t, i / 100.0, rest, end, 5);

			CHECK(v >= was, "%d after %d", v, was);
			was = v;
		}
		CHECK(was == 1023);
		CHECK(abs(pull(&t, 0.5, rest, end, 5) - 512) < 12);

		/* held down at the next start: still right, because the old rest counts */
		struct trigger_cal kept = t.cal;

		trigger_start(&t, &kept, (struct first_look){ end, 12 });
		CHECK(pull(&t, 1, rest, end, 5) == 1023);
		CHECK(pull(&t, 0, rest, end, 5) == 0);

		/* held down at the very first start, then let go and pulled: puts itself right once its way is known */
		trigger_start(&t, &kept, (struct first_look){ rest, 12 });
		pull(&t, 0, rest + (rest - end) / 5, end, 20); /* rests 20 % lower than it used to */
		CHECK(pull(&t, 0, rest + (rest - end) / 5, end, 20) == 0);
		CHECK(pull(&t, 1, rest + (rest - end) / 5, end, 20) == 1023);
	}
	struct calibration a = { 0 }, b = { 0 };

	CHECK(!calibration_differs(&a, &b));
	b.trigger[1].span = -3000;
	CHECK(calibration_differs(&a, &b));
}

/* ---- battery, charging, rumble ---- */

static void test_power(void)
{
	int was = -1;

	for (int mv = 3000; mv <= 4300; mv++) {
		int p = battery_percent(mv);

		CHECK(p >= was && p - was <= 3 + (was < 0) * 9, "%d mV: %d after %d", mv, p, was);
		was = p;
	}
	CHECK(was == 100 && battery_percent(3200) == 0 && battery_percent(3840) == 50);

	CHECK(!charge_allowed(false, 2) && !charge_allowed(false, 4) && charge_allowed(false, 5) && charge_allowed(true, 3) &&
	      !charge_allowed(true, 2) && charge_allowed(true, 42) && !charge_allowed(true, 43) && !charge_allowed(false, 41));
}

static void test_rumble(void)
{
	struct rumble r = { 0 };
	uint16_t d[2];

	rumble_set(&r, 255, 0, 0, 0, 0, 100);
	rumble_step(&r, 4200, 4200, 100, d);
	CHECK(d[LEFT] == 1000 && d[RIGHT] == 0, "kick");
	rumble_step(&r, 4200, 4200, 100 + KICK_MS, d);
	CHECK(d[LEFT] == 714, "3.0 of 4.2 V: %d", d[LEFT]);
	rumble_step(&r, 5000, 0, 200, d);
	CHECK(d[LEFT] == 600, "3.0 of 5 V: %d", d[LEFT]);
	/* never over 3 V after the kick, whatever the level and the supply */
	for (int level = 1; level < 256; level++) {
		for (int mv = 3400; mv <= 5500; mv += 100) {
			rumble_set(&r, level, level, 0, 0, 0, 1000);
			rumble_step(&r, mv, mv, 1000, d);
			rumble_step(&r, mv, mv, 1100, d);
			CHECK(d[0] * mv / 1000 <= MOTOR_MV && d[0] * mv / 1000 >= 1190, "level %d at %d mV: %d", level, mv, d[0]);
		}
	}
	rumble_set(&r, 255, 255, 0, 0, 0, 1000);
	rumble_step(&r, 4000, 4000, 1000 + RUMBLE_MAX_MS - 1, d);
	CHECK(d[0]);
	rumble_step(&r, 4000, 4000, 1000 + RUMBLE_MAX_MS, d);
	CHECK(!d[0] && !d[1], "stops without a new message");
	rumble_set(&r, 255, 255, 0, 0, 0, 5000);
	rumble_step(&r, 3390, 3390, 5000, d);
	CHECK(!d[0], "not with a low battery");
	rumble_step(&r, 5000, 0, 5001, d);
	CHECK(d[0], "but on the cable");
	/* the plain gamepad's message: wait 100 ms, 200 ms on, twice */
	rumble_set(&r, 0, 128, 100, 200, 1, 0);
	static const struct { int at, on; } want[] = { { 50, 0 }, { 150, 1 }, { 299, 1 }, { 350, 0 }, { 450, 1 }, { 600, 0 }, { 900, 0 } };

	for (unsigned i = 0; i < sizeof(want) / sizeof(want[0]); i++) {
		rumble_step(&r, 4000, 4000, want[i].at, d);
		CHECK(!!d[1] == want[i].on, "at %d: %d", want[i].at, d[1]);
	}
}

/* ---- reports ---- */

static int get16(const uint8_t *d)
{
	return (int16_t)(d[0] | d[1] << 8);
}

static void test_reports(void)
{
	struct pad_state s = { .stick = { { 100, -32768 }, { 32767, 0 } }, .trigger = { 1023, 512 } };
	struct pad_in p;
	uint8_t x[XINPUT_LEN], i[SINPUT_LEN];
	struct motion m = { .us = 0x12345678, .accel = { 1, -2, 4096 }, .turn = { 7, 8, -9 } };

	s.buttons = 1 << BTN_A | 1 << BTN_HOME | 1 << BTN_UP | 1 << BTN_RIGHT;
	report_plain(&s, &p);
	CHECK(p.left_x == 32868 && p.left_y == 0 && p.right_x == 65535 && p.right_y == 32768 && p.left_trigger == 1023);
	CHECK(p.buttons == (PAD_A | PAD_HOME) && p.hat == PAD_HAT_UP_RIGHT);
	s.buttons = 1 << BTN_UP | 1 << BTN_DOWN | 1 << BTN_LEFT; /* both ways at once cancel out */
	report_plain(&s, &p);
	CHECK(p.hat == PAD_HAT_LEFT && p.buttons == 0);

	/* the same places as in Linux's xpad360_process_packet() */
	static const struct { enum button b; int byte, bit; } xpad[] = {
		{ BTN_UP, 2, 0 }, { BTN_DOWN, 2, 1 }, { BTN_LEFT, 2, 2 }, { BTN_RIGHT, 2, 3 }, { BTN_START, 2, 4 }, { BTN_SELECT, 2, 5 },
		{ BTN_LS, 2, 6 }, { BTN_RS, 2, 7 }, { BTN_L, 3, 0 }, { BTN_R, 3, 1 }, { BTN_HOME, 3, 2 }, { BTN_A, 3, 4 },
		{ BTN_B, 3, 5 }, { BTN_X, 3, 6 }, { BTN_Y, 3, 7 },
	};

	for (int k = 0; k < BTN_COUNT; k++) {
		s.buttons = 1 << xpad[k].b;
		report_xinput(&s, x);
		CHECK((x[2] | x[3] << 8) == 1 << (xpad[k].bit + 8 * (xpad[k].byte - 2)), "button %d", xpad[k].b);
	}
	CHECK(x[0] == 0 && x[1] == 20 && x[4] == 255 && x[5] == 128);
	CHECK(get16(x + 6) == 100 && get16(x + 8) == 32767 && get16(x + 10) == 32767 && get16(x + 12) == -1);

	report_sinput(&s, &m, 77, i);
	CHECK(i[0] == 4 && i[1] == 77 && i[2] == 1 << 3 && get16(i + 8) == -32768 && get16(i + 10) == 32767);
	CHECK(get16(i + 14) == 32767 && abs(get16(i + 16)) < 40 && i[18] == 0x78 && i[21] == 0x12);
	CHECK(get16(i + 24) == -2 && get16(i + 26) == 4096 && get16(i + 32) == -9);
	s.trigger[0] = 0;
	report_sinput(&s, &m, 77, i);
	CHECK(get16(i + 14) == -32768);
	sinput_features(true, 7500, (const uint8_t[6]){ 1, 2, 3, 4, 5, 6 }, i);
	CHECK(i[0] == 2 && i[3] == 0xFD && i[7] == (7500 & 255) && i[13] == 0xFF && i[19] == 1);
}

int main(void)
{
	test_buttons();
	test_sticks();
	test_triggers();
	test_power();
	test_rumble();
	test_reports();
	printf("%d checks, %d wrong\n", checks, bad);
	return bad != 0;
}
