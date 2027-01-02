/* SPDX-License-Identifier: Apache-2.0 */
#include "logic.h"
#include <math.h>
#include <stddef.h>

/* ---- buttons ---- */

void buttons_start(struct buttons *b, uint16_t raw, uint32_t now)
{
	b->down = raw;
	for (int i = 0; i < BTN_COUNT; i++) {
		b->changed[i] = now - BOUNCE_MS;
	}
}

uint16_t buttons_step(struct buttons *b, uint16_t raw, uint32_t now)
{
	uint16_t differs = raw ^ b->down;

	for (int i = 0; differs; i++, differs >>= 1) {
		if ((differs & 1) && now - b->changed[i] >= BOUNCE_MS) {
			b->down ^= 1u << i;
			b->changed[i] = now;
		}
	}
	return b->down;
}

/* ---- what each button does ---- */

void keys_default(struct keys *k)
{
	*k = (struct keys){ 0 };
	for (int i = 0; i < BTN_COUNT; i++) {
		k->acts_as[i] = i;
	}
}

bool keys_check(struct keys *k)
{
	bool good = !(k->turbo & (1u << BTN_HOME | 1u << BTN_COUNT));

	for (int i = 0; i < BTN_COUNT; i++) {
		good = good && k->acts_as[i] < BTN_COUNT && (k->acts_as[i] == BTN_HOME) == (i == BTN_HOME);
	}
	if (!good) {
		keys_default(k);
	}
	return good;
}

void keys_change_start(struct keymap *m, uint16_t down, uint32_t now)
{
	m->step = KEYS_FIRST;
	m->was = down; /* what is still held from before counts only after it was let go */
	m->seen = 0;
	m->since = now;
}

static bool keys_change(struct keymap *m, uint16_t down, uint32_t now)
{
	uint16_t fresh = down & ~m->was;
	bool changed = false;

	if (now - m->since >= KEYS_WAIT_MS || HELD(fresh, BTN_HOME)) {
		m->step = KEYS_LET_GO;
		return false;
	}
	for (int i = 0; i < BTN_COUNT && m->step != KEYS_LET_GO; i++) {
		if (HELD(fresh, i)) {
			m->pressed[i] = now;
			m->since = now;
			m->seen |= 1u << i;
			if (m->step == KEYS_SECOND) {
				changed = m->keys.acts_as[m->first] != i;
				m->keys.acts_as[m->first] = i;
				m->step = KEYS_LET_GO;
			}
		} else if (!HELD(m->seen, i)) {
			continue;
		} else if (HELD(down, i) && now - m->pressed[i] >= KEYS_HOLD_MS) {
			m->keys.turbo ^= 1u << i;
			changed = true;
			m->step = KEYS_LET_GO;
		} else if (m->step == KEYS_FIRST && !HELD(down, i) && HELD(m->was, i)) {
			m->first = i;
			m->step = KEYS_SECOND;
		}
	}
	return changed;
}

uint16_t keys_step(struct keymap *m, uint16_t down, uint32_t now, bool *changed)
{
	uint16_t fresh = down & ~m->was, out = 0;

	*changed = false;
	if (m->step == KEYS_LET_GO && !down) {
		m->step = KEYS_IDLE;
	} else if (m->step == KEYS_FIRST || m->step == KEYS_SECOND) {
		*changed = keys_change(m, down, now);
	}
	m->was = down;
	if (m->step != KEYS_IDLE) {
		return 0; /* the host sees none of this */
	}
	for (int i = 0; i < BTN_COUNT; i++) {
		if (HELD(fresh, i)) {
			m->pressed[i] = now;
		}
		if (HELD(down, i) && !(HELD(m->keys.turbo, i) && (now - m->pressed[i]) / TURBO_MS % 2)) {
			out |= 1u << m->keys.acts_as[i];
		}
	}
	return out;
}

/* ---- HOME ---- */

void home_start(struct home *h, uint16_t held)
{
	*h = (struct home){ .with = held & ~(1u << BTN_HOME), .done = true, .early = true, .chord = true };
}

enum wish home_step(struct home *h, uint16_t down, uint32_t now)
{
	uint16_t with = down & ~(1u << BTN_HOME);

	if (!HELD(down, BTN_HOME)) {
		*h = (struct home){ .since = now, .down_since = now };
		return NO_WISH;
	}
	if (!h->early && now - h->down_since >= SURELY_MS) {
		h->early = true; /* once */
		return WISH_OFF;
	}
	h->chord |= with;
	if (with != h->with) {
		h->with = with;
		h->since = now;
		h->done = false;
	} else if (now - h->since >= HOLD_MS && !h->done) {
		h->done = true;
		return with == 1u << BTN_START ? WISH_PAIR : with == 1u << BTN_SELECT ? WISH_KEYS : h->chord ? NO_WISH : WISH_OFF;
	}
	return NO_WISH;
}

/* ---- two buttons on one reading ---- */

static uint8_t pair(float part)
{
	return part > 0.80f ? 0 : part > 0.47f ? PRESS : part > 0.307f ? FRONT : PRESS | FRONT;
}

uint16_t pairs_step(struct supply *s, uint16_t left, uint16_t right)
{
	float most = left > right ? left : right;
	bool first = !s->reads;

	if (first) {
		s->reads = most > 0.8f * SUPPLY_READS ? most : SUPPLY_READS; /* both pairs held while it starts: suppose 3.3 V */
	} else if (most > 0.9f * s->reads) {
		s->reads += (most - s->reads) / 64;
	}

	for (int i = 0; i < 2; i++) {
		uint8_t now = pair((i ? right : left) / s->reads);

		if (first || now == s->last[i]) {
			s->sure[i] = now;
		}
		s->last[i] = now;
	}

	uint8_t l = s->sure[0], r = s->sure[1];

	return (l & FRONT ? 1u << BTN_SELECT : 0) | (l & PRESS ? 1u << BTN_LS : 0) | (r & FRONT ? 1u << BTN_START : 0) | (r & PRESS ? 1u << BTN_RS : 0);
}

uint16_t of_supply(const struct supply *s, uint16_t reading)
{
	float v = reading * (float)ADC_MAX / s->reads;

	return v < ADC_MAX ? (uint16_t)(v + 0.5f) : ADC_MAX;
}

/* ---- analog inputs ---- */

#define TREMBLE 6.0f     /* smaller movements than this are noise */
#define STILL 25.0f      /* stays within this of its slow mean: nobody moves it */
#define STILL_MS 1000
#define FOLLOW 0.05f     /* a resting centre is followed by this much a millisecond */
static float size_of(float v)
{
	return v < 0 ? -v : v;
}

#define MIDDLE ((ADC_MAX + 1) / 2)

static void input_start(struct input *in, uint16_t v)
{
	in->last = in->held = in->slow = v;
	in->still = 0;
	in->part = 0;
}

static float input_step(struct input *in, uint16_t raw)
{
	float v = (in->last + raw) / 2; /* half a millisecond late */

	in->last = raw;
	if (v > in->held + TREMBLE) {
		in->held = v - TREMBLE;
	} else if (v < in->held - TREMBLE) {
		in->held = v + TREMBLE;
	}
	in->slow += (v - in->slow) / 64;
	if (size_of(v - in->slow) > STILL) {
		in->still = 0;
	} else if (in->still < UINT16_MAX) {
		in->still++;
	}
	return in->held;
}

static float clamp(float v, float low, float high)
{
	return v < low ? low : v > high ? high : v;
}

static void follow(uint16_t *centre, struct input *in)
{
	/* whole steps only, so that the centre can be a plain number in flash */
	in->part += clamp(in->held - *centre, -FOLLOW, FOLLOW);
	if (in->part >= 1 || in->part <= -1) {
		*centre += in->part > 0 ? 1 : -1;
		in->part = 0;
	}
}

/* ---- sticks ---- */

/* How the module lies in the case nobody has tried yet. In a Joy-Con its cable runs up or down, here it runs to the side, so its two
 * directions have most likely changed places. Which way each one counts is not known. The player can show both: see stick_lesson. */
#define TURN_GUESS TURN_SWAPPED

#define FIRST_REACH 4000 /* before the edge was ever touched. A Joy-Con stick should give about 6000 */
#define REST_ZONE 0.06f  /* a still stick this near to the centre is at rest, and the centre follows it */
#define NEAR 300         /* a centre this near to the known one is a centre. Further off a thumb may lie on the stick */
#define FAR 0.10f        /* a centre this far from the first one has wandered */

void stick_start(struct stick *s, const struct stick_cal *kept, const struct first_look look[2])
{
	*s = (struct stick){ .cal = *kept };
	for (int a = 0; a < 2; a++) {
		struct stick_cal *c = &s->cal;
		int from_kept = (int)look[a].mean - c->centre[a];
		bool calm = look[a].spread <= 2 * STILL;
		bool near = c->home[a] ? from_kept < NEAR && from_kept > -NEAR
					 : look[a].mean > ADC_MAX / 4 && look[a].mean < ADC_MAX * 3 / 4;

		if (calm && near) {
			c->centre[a] = look[a].mean;
			c->home[a] = c->home[a] ? c->home[a] : look[a].mean;
		} else if (!c->centre[a]) {
			c->centre[a] = MIDDLE;
		}
		for (int d = 0; d < 2; d++) {
			c->reach[a][d] = c->reach[a][d] ? c->reach[a][d] : FIRST_REACH;
		}
		input_start(&s->in[a], look[a].mean);
	}
}

#define SHOWN 0.6f /* this far out is meant, while the other direction stays under half of it */
#define SHOWN_MS 300

static void stick_lesson(struct stick *s, const float way[2])
{
	int a = size_of(way[X]) > size_of(way[Y]) ? X : Y;
	bool meant = size_of(way[a]) > SHOWN && size_of(way[!a]) < SHOWN / 2;
	bool now = s->lesson == SHOW_RIGHT ? meant
		 : s->lesson == SHOW_UP ? meant && a == (s->learning & TURN_SWAPPED ? X : Y)
					: size_of(way[a]) < 0.2f;

	if (++s->taking > LESSON_MS) {
		s->lesson = NO_LESSON;
		return;
	}
	s->shown = now ? s->shown + 1 : 0;
	if (s->shown < SHOWN_MS) {
		return;
	}
	s->shown = 0;
	if (s->lesson == SHOW_RIGHT) {
		s->learning = TURN_TAUGHT | (a == Y ? TURN_SWAPPED : 0) | (way[a] < 0 ? TURN_X : 0);
		s->lesson = LET_GO;
	} else if (s->lesson == LET_GO) {
		s->lesson = SHOW_UP;
	} else {
		s->cal.turned = s->learning | (way[a] > 0 ? TURN_Y : 0); /* it was pushed up, and down is the positive one */
		s->lesson = NO_LESSON;
	}
}

void stick_step(struct stick *s, const uint16_t raw[2], int16_t out[2])
{
	struct stick_cal *c = &s->cal;
	float way[2];
	bool still = true;

	for (int a = 0; a < 2; a++) {
		float d = input_step(&s->in[a], raw[a]) - c->centre[a];
		uint16_t *reach = &c->reach[a][d > 0];

		if (size_of(d) > *reach + 4) {
			*reach += (size_of(d) - *reach) / 4; /* by steps, so that one wrong reading does little */
		}
		way[a] = clamp(d / *reach, -1, 1);
		still = still && s->in[a].still >= STILL_MS;
	}

	float r = sqrtf(way[X] * way[X] + way[Y] * way[Y]);

	if (still && r < REST_ZONE) {
		for (int a = 0; a < 2; a++) {
			follow(&c->centre[a], &s->in[a]);
			s->wandered |= c->home[a] && size_of((float)c->centre[a] - c->home[a]) > FAR * c->reach[a][0];
		}
	} else if (still && r < 0.4f && s->in[X].still > 20000 && s->in[Y].still > 20000) {
		s->wandered = true; /* 20 s without the slightest movement, beside the centre: that's no thumb */
	}

	/* round dead zone; it starts from 0 at its edge, so nothing jumps */
	float grow = r <= DEAD_ZONE ? 0 : clamp((r - DEAD_ZONE) / (EDGE - DEAD_ZONE), 0, 1) / r;

	if (s->lesson) {
		stick_lesson(s, way);
		out[X] = out[Y] = 0;
		return;
	}
	int turned = c->turned & TURN_TAUGHT ? c->turned : TURN_GUESS;

	for (int a = 0; a < 2; a++) {
		float w = way[turned & TURN_SWAPPED ? !a : a] * (turned & (a == X ? TURN_X : TURN_Y) ? -1 : 1);

		out[a] = (int16_t)clamp(w * grow * 32768, -32768, 32767);
	}
}

/* ---- triggers ---- */

#define PULLED 400        /* a movement this big is a finger, not warmth */
#define FIRST_SPAN (3 * PULLED) /* grows with every deeper pull */
#define TRIGGER_DEAD 0.04f
#define NO_PULL_MS 10000 /* the first pull ever, and it stays like this without a tremble: it was let go, after being held from the start */

void trigger_start(struct trigger *t, const struct trigger_cal *kept, struct first_look look)
{
	int away = (int)look.mean - kept->rest;
	int wide = kept->span < 0 ? -kept->span : kept->span;

	*t = (struct trigger){ .cal = *kept, .returned = kept->span != 0 };
	/* Held down while the gamepad starts: keep the rest from last time. */
	if (!kept->rest || (look.spread <= 2 * STILL && away < wide / 8 && away > -wide / 8)) {
		t->cal.rest = look.mean;
	}
	input_start(&t->in, look.mean);
}

uint16_t trigger_step(struct trigger *t, uint16_t raw)
{
	struct trigger_cal *c = &t->cal;
	float d = input_step(&t->in, raw) - c->rest;

	if (!c->span) { /* the very first pull tells which way the reading goes */
		if (size_of(d) < PULLED) {
			t->returned |= t->in.still >= NO_PULL_MS;
			return 0;
		}
		c->span = d > 0 ? FIRST_SPAN : -FIRST_SPAN;
	}

	float pulled = d / c->span;

	if (pulled > 1) {
		c->span += (int16_t)((d - c->span) / 4);
		pulled = 1;
	} else if (pulled < -0.1f) { /* below rest: it had been held down at the start */
		c->span = (int16_t)clamp(c->span - d, -ADC_MAX, ADC_MAX);
		c->rest = t->in.held;
	} else if (pulled < 0.08f && t->in.still >= STILL_MS) {
		follow(&c->rest, &t->in);
	}
	if (!t->returned && pulled > 0.5f && t->in.still >= NO_PULL_MS) {
		c->rest = t->in.held;
		c->span = 0;
		t->in.still = 0;
		return 0;
	}
	t->returned |= pulled < 0.1f && t->in.still >= NO_PULL_MS;
	return (uint16_t)(clamp((pulled - TRIGGER_DEAD) / (1 - 2 * TRIGGER_DEAD), 0, 1) * 1023 + 0.5f);
}

bool calibration_check(struct calibration *c)
{
	bool good = true;

	for (int i = 0; i < 2; i++) {
		const struct stick_cal *s = &c->stick[i];
		const struct trigger_cal *t = &c->trigger[i];

		for (int k = 0; k < 2; k++) {
			good = good && s->centre[k] <= ADC_MAX && s->home[k] <= ADC_MAX;
			for (int d = 0; d < 2; d++) {
				/* never learned, or from FIRST_REACH to all there is */
				good = good && (!s->reach[k][d] || (s->reach[k][d] >= FIRST_REACH && s->reach[k][d] <= ADC_MAX));
			}
		}
		good = good && !(s->turned & ~(TURN_TAUGHT | TURN_SWAPPED | TURN_X | TURN_Y));
		good = good && t->rest <= ADC_MAX && (!t->span || (t->span >= FIRST_SPAN && t->span <= ADC_MAX) || (t->span <= -FIRST_SPAN && t->span >= -ADC_MAX));
	}
	if (!good) {
		*c = (struct calibration){ 0 };
	}
	return good;
}

static bool off(int a, int b, int by)
{
	return a - b > by || b - a > by;
}

bool calibration_differs(const struct calibration *a, const struct calibration *b)
{
	for (int i = 0; i < 2; i++) {
		const struct stick_cal *s = &a->stick[i], *t = &b->stick[i];

		for (int k = 0; k < 2; k++) {
			if (off(s->centre[k], t->centre[k], 40) || s->home[k] != t->home[k] ||
			    off(s->reach[k][0], t->reach[k][0], 60) || off(s->reach[k][1], t->reach[k][1], 60)) {
				return true;
			}
		}
		if (s->turned != t->turned || off(a->trigger[i].rest, b->trigger[i].rest, 40) || off(a->trigger[i].span, b->trigger[i].span, 60)) {
			return true;
		}
	}
	return false;
}

/* ---- battery ---- */

uint8_t battery_percent(uint32_t mv)
{
	/* an ordinary 4.2 V lithium cell with almost no load */
	static const struct { uint16_t mv; uint8_t percent; } curve[] = {
		{ 3270, 0 }, { 3610, 5 }, { 3690, 10 }, { 3710, 15 }, { 3730, 20 }, { 3770, 30 }, { 3800, 40 }, { 3840, 50 },
		{ 3870, 60 }, { 3950, 70 }, { 4020, 80 }, { 4110, 90 }, { 4180, 100 },
	};
	const int last = sizeof(curve) / sizeof(curve[0]) - 1;

	if (mv <= curve[0].mv) {
		return 0;
	}
	for (int i = 1; i <= last; i++) {
		if (mv < curve[i].mv) {
			return curve[i - 1].percent + (mv - curve[i - 1].mv) * (curve[i].percent - curve[i - 1].percent) /
							      (curve[i].mv - curve[i - 1].mv);
		}
	}
	return 100;
}

/* ---- rumble ---- */

#define WEAKEST_MV 1200 /* below this a small motor stops turning */

void rumble_set(struct rumble *r, uint8_t left, uint8_t right, uint32_t delay, uint32_t time, uint32_t repeats, uint32_t now)
{
	r->level[LEFT] = left;
	r->level[RIGHT] = right;
	r->from = now;
	r->delay = delay;
	r->time = time ? time : RUMBLE_MAX_MS;
	r->repeats = repeats;
}

void rumble_step(struct rumble *r, uint32_t battery_mv, bool alone, uint32_t now, uint16_t duty[2])
{
	uint32_t t = now - r->from, round = r->delay + r->time, most = r->time == RUMBLE_STAYS ? RUMBLE_STAYS : RUMBLE_MAX_MS;
	bool play = (r->level[LEFT] || r->level[RIGHT]) && t < most && t < round * (r->repeats + 1) &&
		    !(alone && battery_mv < BATTERY_RUMBLE_MV);

	if (!play && t >= most) {
		r->level[LEFT] = r->level[RIGHT] = 0; /* so that it can't come back when the clock has gone round */
	}
	play = play && t % round >= r->delay;
	for (int m = 0; m < 2; m++) {
		bool on = play && r->level[m];
		uint32_t mv = WEAKEST_MV + (MOTOR_MV - WEAKEST_MV) * r->level[m] / 255;

		if (on && !r->on[m]) {
			r->on_since[m] = now;
		}
		r->on[m] = on;
		duty[m] = !on ? 0 : now - r->on_since[m] < KICK_MS || battery_mv <= mv ? 1000 : mv * 1000 / battery_mv;
	}
}
