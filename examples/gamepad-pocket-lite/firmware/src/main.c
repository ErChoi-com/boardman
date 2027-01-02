/* SPDX-License-Identifier: Apache-2.0
 *
 * The pocket gamepad. Once a millisecond: look at everything, work it out (logic.c), hand it to the radio or the cable.
 *
 * Held while it is switched on, and remembered:
 *   A: Bluetooth, standard gamepad     B: Bluetooth, SInput for Steam and SDL
 *   X: cable, plain gamepad (phones)   Y: cable, Xbox way (computers)
 *   SELECT: forget what the sticks and triggers learned
 *   d-pad down: every button does its own job again, no quick-fire
 *   d-pad right: forget what they learned and which way the sticks lie too. Then push each stick right, let go, push it up. The light stays on until both know.
 * Later: HOME 3 s = off. HOME + START 3 s = pair a new host. HOME + SELECT 3 s = change what a button does (keys_change_start in logic.h).
 * HOME while the cable goes in = drive for a new program.
 */
#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>
#include <stdlib.h>
#include "analog.h"
#include "ble.h"
#include "memory.h"
#include "power.h"
#include "usb.h"

#define OFF_IDLE_MS (10 * 60 * 1000)
#define OFF_HELD_MS (30 * 60 * 1000) /* something is held all the time: a long drive, or it lies under a book */
#define OFF_ALONE_MS (5 * 60 * 1000)

/* ---- kept in flash ---- */

static struct {
	uint8_t sinput, cable_plain;
} mode;
static struct calibration kept;
static struct keymap keymap;

static int load(const char *key, size_t len, settings_read_cb read, void *arg)
{
	void *to = !strcmp(key, "mode") && len == sizeof(mode) ? (void *)&mode
		 : !strcmp(key, "cal") && len == sizeof(kept) ? (void *)&kept
		 : !strcmp(key, "keys") && len == sizeof(keymap.keys) ? &keymap.keys : NULL;

	return to ? MIN(read(arg, to, len), 0) : -ENOENT;
}
SETTINGS_STATIC_HANDLER_DEFINE(pad, "pad", NULL, load, NULL, NULL);

static void pick_mode(uint16_t held, bool lesson)
{
	/* what was kept may be from another program, or damaged */
	mode.sinput = mode.sinput == 1;
	mode.cable_plain = mode.cable_plain == 1;
	if (!calibration_check(&kept)) {
		printk("what the sticks had learned made no sense: forgotten\n");
	}
	if (HELD(held, BTN_DOWN)) {
		keys_default(&keymap.keys);
		settings_save_one("pad/keys", &keymap.keys, sizeof(keymap.keys));
	} else {
		keys_check(&keymap.keys); /* also when there was nothing */
	}

	uint8_t sinput = HELD(held, BTN_B) || (mode.sinput && !HELD(held, BTN_A));
	uint8_t plain = HELD(held, BTN_X) || (mode.cable_plain && !HELD(held, BTN_Y));

	if (sinput != mode.sinput || plain != mode.cable_plain) {
		mode.sinput = sinput;
		mode.cable_plain = plain;
		settings_save_one("pad/mode", &mode, sizeof(mode));
	}
	if (HELD(held, BTN_SELECT) || lesson) {
		kept = (struct calibration){ .stick = { { .turned = kept.stick[LEFT].turned }, { .turned = kept.stick[RIGHT].turned } } };
	}
	printk("Bluetooth: %s. Cable: %s.\n", sinput ? "SInput" : "standard", plain ? "plain" : "Xbox way");
}

/* ---- buttons ---- */

#define PIN(node, prop, i) GPIO_DT_SPEC_GET_BY_IDX(node, prop, i),
static const struct gpio_dt_spec pin[] = { DT_FOREACH_PROP_ELEM(DT_PATH(zephyr_user), button_gpios, PIN) };
static const uint8_t bit[] = DT_PROP(DT_PATH(zephyr_user), button_bits);
BUILD_ASSERT(ARRAY_SIZE(pin) == ARRAY_SIZE(bit));

static struct supply supply;

/* Eleven have a pin each; SELECT, START and the sticks' presses come out of two of the readings. */
static uint16_t look_at_buttons(const uint16_t v[IN_COUNT])
{
	uint16_t raw = pairs_step(&supply, v[IN_PAIR_L], v[IN_PAIR_R]);

	for (int i = 0; i < ARRAY_SIZE(pin); i++) {
		bool held = bit[i] == BTN_HOME ? power_home() : gpio_pin_get_dt(&pin[i]) > 0;

		raw |= held << bit[i];
	}
	return raw;
}

/* ---- sticks and triggers ---- */

static struct stick stick[2];
static struct trigger trigger[2];

static void learn_rest(void)
{
	uint32_t sum[IN_PAIR_L] = { 0 };
	uint16_t v[IN_COUNT], low[IN_PAIR_L], high[IN_PAIR_L] = { 0 };
	struct first_look look[IN_PAIR_L];
	uint32_t began = k_uptime_get_32();

	/* the sensors' supply has just been switched on: wait until it stands still */
	for (float was = 0; (supply.reads > was * 1.002f || supply.reads < was * 0.998f) && k_uptime_get_32() - began < 200;) {
		was = supply.reads;
		k_msleep(2);
		analog_read(v);
		supply = (struct supply){ 0 };
		pairs_step(&supply, v[IN_PAIR_L], v[IN_PAIR_R]);
	}
	memset(low, 0xFF, sizeof(low));
	for (int n = 0; n < 64; n++) {
		analog_read(v);
		for (int i = 0; i < IN_PAIR_L; i++) {
			uint16_t part = of_supply(&supply, v[i]);

			sum[i] += part;
			low[i] = MIN(low[i], part);
			high[i] = MAX(high[i], part);
		}
		k_msleep(1);
	}
	for (int i = 0; i < IN_PAIR_L; i++) {
		look[i] = (struct first_look){ sum[i] / 64, high[i] - low[i] };
	}
	stick_start(&stick[LEFT], &kept.stick[LEFT], &look[IN_LX]);
	stick_start(&stick[RIGHT], &kept.stick[RIGHT], &look[IN_RX]);
	trigger_start(&trigger[LEFT], &kept.trigger[LEFT], look[IN_LT]);
	trigger_start(&trigger[RIGHT], &kept.trigger[RIGHT], look[IN_RT]);
}

static void keep_what_was_learned(void)
{
	struct calibration now = {
		.stick = { stick[LEFT].cal, stick[RIGHT].cal }, .trigger = { trigger[LEFT].cal, trigger[RIGHT].cal },
	};

	if (calibration_differs(&now, &kept)) {
		kept = now;
		settings_save_one("pad/cal", &kept, sizeof(kept));
	}
}

static void tell_wandering(void)
{
	static bool told[2];

	for (int side = 0; side < 2; side++) {
		if (stick[side].wandered && !told[side]) {
			told[side] = true;
			printk("the %s stick's centre has wandered, it may be worn: now %u %u, first %u %u\n", side ? "right" : "left",
			       stick[side].cal.centre[X], stick[side].cal.centre[Y], stick[side].cal.home[X], stick[side].cal.home[Y]);
		}
	}
}

/* ---- rumble ---- */

static struct rumble rumble;
static struct k_spinlock rumble_lock;

void rumble_from_host(uint8_t left, uint8_t right, uint32_t delay, uint32_t time, uint32_t repeats)
{
	K_SPINLOCK(&rumble_lock) {
		rumble_set(&rumble, left, right, delay, time, repeats, k_uptime_get_32());
	}
	printk("rumble: left %u, right %u, for %u ms\n", left, right, time);
}

void rumble_plain(const struct pad_rumble *r)
{
	uint8_t strong = r->which & PAD_MOTOR_STRONG ? MIN(r->strong, 100) : 0, weak = r->which & PAD_MOTOR_WEAK ? MIN(r->weak, 100) : 0;

	if (!r->time) {
		strong = weak = 0;
	}
	rumble_from_host(strong * 255 / 100, weak * 255 / 100, r->delay * 10, r->time * 10, r->repeats);
}

/* ---- off ---- */

static void switch_off(void)
{
	keep_what_was_learned();
	ble_run(false); /* so that the host knows at once, and nothing stays pressed there */
	k_msleep(100);
	power_off();
}

/* ---- once a second ---- */

static uint32_t battery_mv;
static uint8_t percent = 100;
static bool full; /* since the cable went in */

static void look_after_power(bool cable, bool motors_run)
{
	static uint8_t empty;
	uint32_t mv = analog_battery_mv();

	/* the motors pull the battery down a little: what it gives meanwhile counts only when it stays low */
	battery_mv = !battery_mv ? mv : !motors_run ? (battery_mv * 7 + mv) / 8 : mv < battery_mv ? (battery_mv * 31 + mv) / 32 : battery_mv;
	percent = battery_percent(battery_mv);
	ble_battery(percent);
	empty = mv < BATTERY_OFF_MV && !cable ? empty + 1 : 0;
	if (empty >= 3) {
		printk("the battery is empty\n");
		switch_off();
	}
	full = cable && (full || battery_mv >= BATTERY_FULL_MV); /* the charger starts and stops by itself, and says nothing */
	tell_wandering();
}

/* ---- the light ---- */

static bool light(bool in_use, bool cable, uint32_t since_change, uint32_t now)
{
	if (stick[LEFT].lesson || stick[RIGHT].lesson) {
		return true;
	}
	if (keymap.step == KEYS_FIRST || keymap.step == KEYS_SECOND) {
		return now % 250 >= 50; /* on, with short gaps: tap or hold a button now */
	}
	if (cable && !in_use && !ble_open()) {
		return full || now % 2000 < 1000; /* on the charger: slow and even, steady once full */
	}
	if (percent < BATTERY_LOW_PERCENT && !cable) {
		return now % 3000 < 60 || (now % 3000 > 200 && now % 3000 < 260); /* two short ones every 3 s: battery low */
	}
	if (in_use) {
		return since_change < 2000; /* connected: on for 2 s, then dark */
	}
	return ble_open() ? now % 250 < 125 : now % 1000 < 80; /* quick: a new host may pair. Slow: looking for a known one */
}

/* ---- */

static K_TIMER_DEFINE(tick, NULL, NULL);

int main(void)
{
	struct buttons buttons;
	struct pad_state s = { 0 };
	uint16_t pressed = 0, tapped = 0;
	struct home home;
	bool cable = false, was_in_use = true, was_quick = true;
	uint32_t changed, active, learned, second = 0;
	int16_t rested[2][2] = { 0 };
	uint16_t pulled[2] = { 0 };

	power_start();
	for (int i = 0; i < ARRAY_SIZE(pin); i++) {
		if (bit[i] != BTN_HOME) {
			gpio_pin_configure_dt(&pin[i], GPIO_INPUT);
		}
	}
	analog_start();
	k_msleep(1);

	uint16_t first[IN_COUNT];

	analog_read(first);
	uint16_t held = look_at_buttons(first);

	if (power_cable() && HELD(held, BTN_HOME)) {
		power_update();
	}
	if (memory_start()) {
		printk("nothing can be remembered\n");
	}
	settings_load_subtree("pad");
	bool lesson = HELD(held, BTN_RIGHT), lessons = lesson;

	pick_mode(held, lesson);
	learn_rest();
	stick[LEFT].lesson = stick[RIGHT].lesson = lesson ? SHOW_RIGHT : NO_LESSON;
	if (!ble_start(mode.sinput)) {
		ble_run(true);
	}

	uint32_t now = k_uptime_get_32();

	buttons_start(&buttons, held, now);
	home_start(&home, held);
	changed = active = learned = now;
	k_timer_start(&tick, K_MSEC(1), K_MSEC(1));

	for (;;) {
		uint16_t v[IN_COUNT], was = buttons.down, duty[2];

		k_timer_status_sync(&tick);
		power_alive();
		analog_read(v);
		now = k_uptime_get_32();

		uint16_t down = buttons_step(&buttons, look_at_buttons(v), now); /* last, so that they are the freshest */
		bool keys_changed;

		s.buttons = keys_step(&keymap, down, now, &keys_changed);
		for (int i = 0; i < IN_PAIR_L; i++) {
			v[i] = of_supply(&supply, v[i]);
		}
		for (int side = 0; side < 2; side++) {
			stick_step(&stick[side], &v[side ? IN_RX : IN_LX], s.stick[side]);
			s.trigger[side] = trigger_step(&trigger[side], v[side ? IN_RT : IN_LT]);
		}

		/* out with it */
		bool on_cable = usb_in_use(), in_use = on_cable || ble_listening();

		/* A host may give the radio a turn only every 50 ms. What was pressed and let go again in between still goes out once, as pressed. */
		tapped = on_cable || !in_use ? 0 : tapped | (s.buttons & ~pressed);
		pressed = s.buttons;

		ble_run(!on_cable);
		if (on_cable) {
			usb_send(&s);
		} else if (ble_now()) {
			struct pad_state seen = s;
			bool sent;

			seen.buttons |= tapped;
			if (mode.sinput) {
				uint8_t r[SINPUT_LEN];

				report_sinput(&seen, percent, r);
				sent = ble_send(r);
			} else {
				struct pad_in r;

				report_plain(&seen, &r);
				sent = ble_send(&r);
			}
			tapped = sent ? 0 : tapped;
		}

		/* motors */
		K_SPINLOCK(&rumble_lock) {
			if (!in_use) {
				rumble.level[LEFT] = rumble.level[RIGHT] = 0;
			}
			rumble_step(&rumble, battery_mv, !cable, k_uptime_get_32(), duty); /* the motors hang on the battery, also on the cable */
		}
		power_motors(duty);

		/* the cable comes and goes */
		if (power_cable() != cable) {
			cable = !cable;
			if (cable && HELD(down, BTN_HOME)) {
				power_update();
			}
			cable ? (void)usb_start(mode.cable_plain) : usb_stop();
			second = now - 1000; /* look at the battery now */
			active = now;
		}

		/* somebody plays? */
		bool moved = down != was, holds = down;

		for (int side = 0; side < 2; side++) {
			holds |= s.trigger[side] > 200;
			if (abs(s.trigger[side] - pulled[side]) > 100) {
				moved = true;
				pulled[side] = s.trigger[side];
			}
		}

		for (int i = 0; i < 4; i++) {
			holds |= abs(s.stick[i / 2][i % 2]) > 8000;
			if (abs(s.stick[i / 2][i % 2] - rested[i / 2][i % 2]) > 3000) {
				moved = true;
				rested[i / 2][i % 2] = s.stick[i / 2][i % 2];
			}
		}
		active = moved ? now : active;
		if (in_use != was_in_use) {
			was_in_use = in_use;
			changed = now;
		}

		bool quick = in_use || stick[LEFT].lesson || stick[RIGHT].lesson; /* a lesson counts the looks as milliseconds */

		if (quick != was_quick) {
			was_quick = quick;
			/* nobody listens: a look every 10 ms is enough, and saves the battery */
			k_timer_start(&tick, K_MSEC(1), quick ? K_MSEC(1) : K_MSEC(10));
		}

		switch (home_step(&home, down, now)) {
		case WISH_PAIR:
			ble_pair_new();
			break;
		case WISH_KEYS:
			keys_change_start(&keymap, down, now);
			break;
		case WISH_OFF:
			if (!cable) { /* on the cable it stays awake to show the charging */
				switch_off();
			}
			break;
		default:
			break;
		}
		if (!cable && (now - active > (holds ? OFF_HELD_MS : OFF_IDLE_MS) || (!in_use && now - MAX(changed, active) > OFF_ALONE_MS))) {
			switch_off();
		}

		if (now - second >= 1000) {
			second = now;
			look_after_power(cable, duty[LEFT] || duty[RIGHT]);
		}
		if (keys_changed) {
			settings_save_one("pad/keys", &keymap.keys, sizeof(keymap.keys));
		}
		if (lessons && !stick[LEFT].lesson && !stick[RIGHT].lesson) {
			lessons = false;
			keep_what_was_learned();
		}
		if (now - learned >= 60000 && now - active > 2000) { /* writing takes a moment: not while somebody plays */
			learned = now;
			keep_what_was_learned();
		}
		power_led(light(in_use, cable, now - changed, now));
	}
}
