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

/* ---- two buttons on one reading ---- */

static void test_pairs(void)
{
	/* 10 k up to the supply; SELECT and START pull down through 5.1 k, a stick's press through 15 k; all 1 % resistors, 50 ohm in the switch */
	static const uint16_t want[4] = { 0, PRESS, FRONT, PRESS | FRONT };

	for (int mv = 2900; mv <= 3400; mv += 50) {
		for (int off = 0; off < 8; off++) {
			double up = off & 1 ? 10100 : 9900, front = (off & 2 ? 5151 : 5049) + 50, press = (off & 4 ? 15150 : 14850) + 50;
			double to_ground[4] = { 1e9, press, front, press * front / (press + front) };
			double full = mv * 16384.0 / 3600;

			for (int l = 0; l < 4; l++) {
				for (int r = 0; r < 4; r++) {
					struct supply s = { 0 };
					uint16_t rest = full, left = full * to_ground[l] / (to_ground[l] + up), right = full * to_ground[r] / (to_ground[r] + up);

					pairs_step(&s, rest, rest);
					uint16_t got = pairs_step(&s, left, right);
					uint16_t is = (want[l] & FRONT ? 1 << BTN_SELECT : 0) | (want[l] & PRESS ? 1 << BTN_LS : 0) |
						      (want[r] & FRONT ? 1 << BTN_START : 0) | (want[r] & PRESS ? 1 << BTN_RS : 0);

					CHECK(got == is, "%d mV, parts %d, pairs %d %d: %04x not %04x", mv, off, l, r, got, is);
					CHECK(s.reads > full * 0.99 - 2, "the supply isn't mistaken for a press");
				}
			}
		}
	}
	/* held while it starts: known all the same, from 3.15 V up */
	struct supply s = { 0 };

	CHECK(pairs_step(&s, 15018 * 0.338, 15018 * 0.6) == (1 << BTN_SELECT | 1 << BTN_RS));
	s.reads = 0;
	CHECK(pairs_step(&s, 15018 * 0.338 * 0.955, 15018 * 0.338 * 0.955) == (1 << BTN_SELECT | 1 << BTN_START));
	/* the supply sags from 3.3 to 3.0 V: a stick in its middle stays there */
	s.reads = 0;
	for (int i = 0; i <= 3000; i++) {
		double full = 15018 - i * 1365.0 / 3000;

		pairs_step(&s, full, full);
		CHECK(abs(of_supply(&s, full / 2) - 8192) < 30, "%d", of_supply(&s, full / 2));
	}
	CHECK(of_supply(&s, 16383) == ADC_MAX);
}

/* ---- sticks ---- */

#define HALF 8192
static const struct stick_cal nothing = { .turned = TURN_TAUGHT }; /* but a module that lies straight */
static int noise; /* plus or minus so much */

static void raw_at(uint16_t raw[2], double x, double y, int cx, int cy, int reach)
{
	raw[X] = cx + x * reach + (noise ? rand() % (2 * noise + 1) - noise : 0);
	raw[Y] = cy + y * reach + (noise ? rand() % (2 * noise + 1) - noise : 0);
}

static void hold(struct stick *s, double x, double y, int cx, int cy, int ms, int16_t out[2])
{
	uint16_t raw[2];

	while (ms--) {
		raw_at(raw, x, y, cx, cy, 6000);
		stick_step(s, raw, out);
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

	/* lying as guessed: the module's second reading is the player's right */
	stick_start(&s, &(struct stick_cal){ 0 }, (struct first_look[2]){ { HALF, 10 }, { HALF, 10 } });
	hold(&s, 0, 1, HALF, HALF, 200, o);
	CHECK(o[X] > 32000 && o[Y] == 0, "guess: %d %d", o[X], o[Y]);

	/* however it lies, the player can show it */
	for (int lie = 0; lie < 8; lie++) {
		double sx = lie & 1 ? -1 : 1, sy = lie & 2 ? -1 : 1;
#define PUSH(x, y, ms) hold(&s, lie & 4 ? sy * (y) : sx * (x), lie & 4 ? sx * (x) : sy * (y), HALF, HALF, ms, o)
		stick_start(&s, &(struct stick_cal){ 0 }, (struct first_look[2]){ { HALF, 10 }, { HALF, 10 } });
		s.lesson = SHOW_RIGHT;
		PUSH(0, 0, 500);
		PUSH(0.7, 0.7, 500);  /* askew: not meant */
		PUSH(1, 0.1, 100);    /* too short */
		PUSH(0, 0, 100);
		CHECK(s.lesson == SHOW_RIGHT && !o[X] && !o[Y]);
		PUSH(1, 0.1, 500);
		CHECK(s.lesson == LET_GO);
		PUSH(0, 0, 500);
		PUSH(1, 0, 500);      /* right once more: still waits for up */
		CHECK(s.lesson == SHOW_UP);
		PUSH(0, -1, 500);
		CHECK(s.lesson == NO_LESSON, "%d", lie);
		PUSH(0, 0, 100);
		PUSH(1, 0, 100);
		CHECK(o[X] > 32000 && abs(o[Y]) < 64, "%d: right %d %d", lie, o[X], o[Y]);
		PUSH(0, 1, 100);
		CHECK(abs(o[X]) < 64 && o[Y] > 32000, "%d: down %d %d", lie, o[X], o[Y]);
		stick_start(&s, &(struct stick_cal){ .turned = s.cal.turned }, (struct first_look[2]){ { HALF, 10 }, { HALF, 10 } });
		PUSH(0, -1, 100);
		CHECK(o[Y] < -32000, "%d: kept", lie);
	}

	/* the module's right is right, its down is down */
	start_at(&s, HALF, HALF);
	hold(&s, 1, 0, HALF, HALF, 200, o);
	CHECK(o[X] > 32000 && o[Y] == 0, "right: %d %d", o[X], o[Y]);
	hold(&s, 0, 1, HALF, HALF, 200, o);
	CHECK(abs(o[X]) < 64 && o[Y] > 32000, "down: %d %d", o[X], o[Y]);

	/* off-centre stick, noise, round the edge: full deflection all the way round, nothing over it */
	noise = 8;
	start_at(&s, 7700, 8600);
	for (int turn = 0; turn < 3; turn++) {
		for (int a = 0; a < 3600; a++) {
			hold(&s, cos(a * M_PI / 1800), sin(a * M_PI / 1800), 7700, 8600, 1, o);
			if (turn == 2) {
				double r = hypot(o[X], o[Y]);

				CHECK(r > 32500 && r < 32769, "edge at %d: %.0f", a / 10, r);
			}
		}
	}

	/* at rest: exactly the centre, in spite of the noise */
	for (int i = 0; i < 2000; i++) {
		hold(&s, 0, 0, 7700, 8600, 1, o);
		CHECK(i < 3 || (o[X] == 0 && o[Y] == 0), "%d %d", o[X], o[Y]);
	}

	/* no jump at the dead zone's edge, never backwards */
	noise = 0;
	start_at(&s, HALF, HALF);
	hold(&s, 1, 0, HALF, HALF, 200, o);
	int was = 0, first = 0;

	for (int i = 0; i <= 6000; i++) {
		hold(&s, i / 6000.0, 0, HALF, HALF, 2, o);
		CHECK(o[X] >= was && o[X] - was < 60, "at %d: %d after %d", i, o[X], was);
		first = !first && o[X] ? i : first;
		was = o[X];
	}
	CHECK(first > 170 && first < 200, "dead zone ends at %d of 6000", first);
	CHECK(was == 32767);

	/* never more than 1 ms late: half way after one reading, there after two */
	start_at(&s, HALF, HALF);
	hold(&s, 1, 0, HALF, HALF, 200, o);
	hold(&s, 0, 0, HALF, HALF, 200, o);
	hold(&s, 0.5, 0, HALF, HALF, 1, o);
	CHECK(o[X] > 7000, "after 1: %d", o[X]);
	hold(&s, 0.5, 0, HALF, HALF, 1, o);
	was = o[X];
	hold(&s, 0.5, 0, HALF, HALF, 50, o);
	CHECK(was > 15900 && abs(o[X] - was) < 100, "after 2: %d, in the end %d", was, o[X]);

	/* warmth moves the centre by 3 % in two minutes: it is followed */
	start_at(&s, HALF, HALF);
	noise = 6;
	for (int i = 0; i < 120000; i++) {
		hold(&s, 0, 0, HALF + i * 180 / 120000, HALF, 1, o);
		CHECK(o[X] == 0 && o[Y] == 0);
	}
	CHECK(abs(s.cal.centre[X] - HALF - 180) < 25 && !s.wandered, "centre %d", s.cal.centre[X]);
	/* a worn stick: 12 % */
	for (int i = 0; i < 400000; i++) {
		hold(&s, 0, 0, HALF + 180 + i * 540 / 400000, HALF, 1, o);
	}
	CHECK(s.wandered && o[Y] == 0, "centre %d", s.cal.centre[X]);

	/* a thumb that holds half way for 10 s is not a new centre */
	start_at(&s, HALF, HALF);
	hold(&s, 0.3, 0, HALF, HALF, 10000, o);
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

	stick_step(&s, wild, o);
	hold(&s, 0, 0, 8000, 8100, 5, o);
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

/* ---- battery, rumble ---- */

static void test_power(void)
{
	int was = -1;

	for (int mv = 3000; mv <= 4300; mv++) {
		int p = battery_percent(mv);

		CHECK(p >= was && p - was <= 3 + (was < 0) * 9, "%d mV: %d after %d", mv, p, was);
		was = p;
	}
	CHECK(was == 100 && battery_percent(3200) == 0 && battery_percent(3840) == 50);
}

static void test_rumble(void)
{
	struct rumble r = { 0 };
	uint16_t d[2];

	rumble_set(&r, 255, 0, 0, 0, 0, 100);
	rumble_step(&r, 4200, true, 100, d);
	CHECK(d[LEFT] == 1000 && d[RIGHT] == 0, "kick");
	rumble_step(&r, 4200, true, 100 + KICK_MS, d);
	CHECK(d[LEFT] == 714, "3.0 of 4.2 V: %d", d[LEFT]);
	rumble_step(&r, 3750, true, 200, d);
	CHECK(d[LEFT] == 800, "3.0 of 3.75 V: %d", d[LEFT]);
	/* never over 3 V after the kick, whatever the level and the supply */
	for (int level = 1; level < 256; level++) {
		for (int mv = 3400; mv <= 4300; mv += 100) {
			rumble_set(&r, level, level, 0, 0, 0, 1000);
			rumble_step(&r, mv, true, 1000, d);
			rumble_step(&r, mv, true, 1100, d);
			CHECK(d[0] * mv / 1000 <= MOTOR_MV && d[0] * mv / 1000 >= 1190, "level %d at %d mV: %d", level, mv, d[0]);
		}
	}
	rumble_set(&r, 255, 255, 0, 0, 0, 1000);
	rumble_step(&r, 4000, true, 1000 + RUMBLE_MAX_MS - 1, d);
	CHECK(d[0]);
	rumble_step(&r, 4000, true, 1000 + RUMBLE_MAX_MS, d);
	CHECK(!d[0] && !d[1], "stops without a new message");
	rumble_set(&r, 255, 255, 0, 0, 0, 5000);
	rumble_step(&r, 3390, true, 5000, d);
	CHECK(!d[0], "not with a low battery");
	rumble_step(&r, 3390, false, 5001, d);
	CHECK(d[0], "but on the cable");
	/* the plain gamepad's message: wait 100 ms, 200 ms on, twice */
	rumble_set(&r, 0, 128, 100, 200, 1, 0);
	static const struct { int at, on; } want[] = { { 50, 0 }, { 150, 1 }, { 299, 1 }, { 350, 0 }, { 450, 1 }, { 600, 0 }, { 900, 0 } };

	for (unsigned i = 0; i < sizeof(want) / sizeof(want[0]); i++) {
		rumble_step(&r, 4000, true, want[i].at, d);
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

	report_sinput(&s, 77, i);
	CHECK(i[0] == 4 && i[1] == 77 && i[2] == 1 << 3 && get16(i + 8) == -32768 && get16(i + 10) == 32767);
	CHECK(get16(i + 14) == 32767 && abs(get16(i + 16)) < 40);
	for (int k = 18; k < SINPUT_LEN; k++) CHECK(i[k] == 0, "nothing about motion at %d", k);
	s.trigger[0] = 0;
	report_sinput(&s, 77, i);
	CHECK(get16(i + 14) == -32768);
	sinput_features(7500, (const uint8_t[6]){ 1, 2, 3, 4, 5, 6 }, i);
	CHECK(i[0] == 2 && i[3] == 0xF1 && i[7] == (7500 & 255) && i[13] == 0xFF && i[19] == 1);
}

int main(void)
{
	test_buttons();
	test_pairs();
	test_sticks();
	test_triggers();
	test_power();
	test_rumble();
	test_reports();
	printf("%d checks, %d wrong\n", checks, bad);
	return bad != 0;
}
