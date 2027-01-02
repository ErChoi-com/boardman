/* SPDX-License-Identifier: Apache-2.0
 *
 * The pocket gamepad. Once a millisecond: look at everything, work it out (logic.c), hand it to the radio or the cable.
 *
 * Held while it is switched on, and remembered:
 *   A: Bluetooth, standard gamepad     B: Bluetooth, SInput for Steam and SDL
 *   X: cable, plain gamepad (phones)   Y: cable, Xbox way (computers)
 *   SELECT: forget what the sticks and triggers learned
 * Later: HOME 3 s = off. HOME + START 3 s = pair a new host. HOME while the cable goes in = drive for a new program.
 */
#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>
#include <stdlib.h>
#include "analog.h"
#include "ble.h"
#include "motion.h"
#include "power.h"
#include "usb.h"

#define HOLD_MS 3000
#define OFF_IDLE_MS (10 * 60 * 1000)
#define OFF_ALONE_MS (5 * 60 * 1000)

/* ---- kept in flash ---- */

static struct {
	uint8_t sinput, cable_plain;
} mode;
static struct calibration kept;

static int load(const char *key, size_t len, settings_read_cb read, void *arg)
{
	void *to = !strcmp(key, "mode") && len == sizeof(mode) ? (void *)&mode : !strcmp(key, "cal") && len == sizeof(kept) ? &kept : NULL;

	return to ? MIN(read(arg, to, len), 0) : -ENOENT;
}
SETTINGS_STATIC_HANDLER_DEFINE(pad, "pad", NULL, load, NULL, NULL);

static void pick_mode(uint16_t held)
{
	uint8_t sinput = HELD(held, BTN_B) || (mode.sinput && !HELD(held, BTN_A));
	uint8_t plain = HELD(held, BTN_X) || (mode.cable_plain && !HELD(held, BTN_Y));

	if (sinput != mode.sinput || plain != mode.cable_plain) {
		mode.sinput = sinput;
		mode.cable_plain = plain;
		settings_save_one("pad/mode", &mode, sizeof(mode));
	}
	if (HELD(held, BTN_SELECT)) {
		kept = (struct calibration){ 0 };
	}
	printk("Bluetooth: %s. Cable: %s.\n", sinput ? "SInput" : "standard", plain ? "plain" : "Xbox way");
}

/* ---- buttons ---- */

#define PIN(node, prop, i) GPIO_DT_SPEC_GET_BY_IDX(node, prop, i),
static const struct gpio_dt_spec pin[] = { DT_FOREACH_PROP_ELEM(DT_PATH(zephyr_user), button_gpios, PIN) };
BUILD_ASSERT(ARRAY_SIZE(pin) == BTN_COUNT);

static uint16_t look_at_buttons(void)
{
	uint16_t raw = 0;

	for (int i = 0; i < BTN_COUNT; i++) {
		raw |= (gpio_pin_get_dt(&pin[i]) > 0) << i;
	}
	return raw;
}

/* ---- sticks and triggers ---- */

static struct stick stick[2];
static struct trigger trigger[2];

static void learn_rest(void)
{
	uint32_t sum[IN_COUNT] = { 0 };
	uint16_t v[IN_COUNT], low[IN_COUNT], high[IN_COUNT] = { 0 };
	struct first_look look[IN_COUNT];

	memset(low, 0xFF, sizeof(low));
	for (int n = 0; n < 64; n++) {
		analog_read(v);
		for (int i = 0; i < IN_COUNT; i++) {
			sum[i] += v[i];
			low[i] = MIN(low[i], v[i]);
			high[i] = MAX(high[i], v[i]);
		}
		k_msleep(1);
	}
	for (int i = 0; i < IN_COUNT; i++) {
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

/* ---- once a second ---- */

static uint32_t battery_mv;
static uint8_t percent = 100;

static void look_after_power(bool cable, bool motors_run)
{
	static uint32_t n;
	static uint8_t empty;
	static bool charge;
	uint32_t mv = analog_battery_mv();

	battery_mv = !battery_mv ? mv : motors_run ? battery_mv : (battery_mv * 7 + mv) / 8;
	percent = battery_percent(battery_mv);
	ble_battery(percent);
	empty = mv < BATTERY_OFF_MV && !cable ? empty + 1 : 0;
	if (empty >= 3) {
		printk("the battery is empty\n");
		keep_what_was_learned();
		power_off();
	}
	if (cable && n++ % 10 == 0) {
		charge = charge_allowed(charge, power_chip_celsius());
		power_charge(charge);
	} else if (!cable) {
		n = 0;
		charge = false;
		power_charge(false);
	}
	tell_wandering();
}

/* ---- the light ---- */

static bool light(bool in_use, uint32_t since_change, uint32_t now)
{
	if (percent < BATTERY_LOW_PERCENT && !power_cable()) {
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
	struct motion motion = { 0 };
	bool has_motion = false, cable = false, was_in_use = true, long_press_done = false;
	uint32_t changed, active, held_since, learned, second = 0;
	int16_t rested[2][2] = { 0 };

	power_start();
	for (int i = 0; i < BTN_COUNT; i++) {
		gpio_pin_configure_dt(&pin[i], GPIO_INPUT);
	}
	k_msleep(1);

	uint16_t held = look_at_buttons();

	if (power_cable() && HELD(held, BTN_HOME)) {
		power_update();
	}
	settings_subsys_init();
	settings_load_subtree("pad");
	pick_mode(held);
	analog_start();
	learn_rest();
	motion_stop(); /* after a restart it may still be on */
	has_motion = mode.sinput && motion_start();
	if (!ble_start(mode.sinput, has_motion)) {
		ble_run(true);
	}

	uint32_t now = k_uptime_get_32();

	buttons_start(&buttons, held, now);
	changed = active = held_since = learned = now;
	k_timer_start(&tick, K_MSEC(1), K_MSEC(1));

	for (;;) {
		uint16_t v[IN_COUNT], was = buttons.down, duty[2];

		k_timer_status_sync(&tick);
		power_alive();
		analog_read(v);
		now = k_uptime_get_32();
		s.buttons = buttons_step(&buttons, look_at_buttons(), now); /* last, so that they are the freshest */
		for (int side = 0; side < 2; side++) {
			stick_step(&stick[side], side, &v[side ? IN_RX : IN_LX], s.stick[side]);
			s.trigger[side] = trigger_step(&trigger[side], v[side ? IN_RT : IN_LT]);
		}

		/* out with it */
		bool on_cable = usb_in_use(), in_use = on_cable || ble_listening();

		ble_run(!on_cable);
		if (on_cable) {
			usb_send(&s);
		} else if (ble_now()) {
			if (mode.sinput) {
				uint8_t r[SINPUT_LEN];

				if (has_motion) {
					motion_read(&motion);
				}
				report_sinput(&s, &motion, percent, r);
				ble_send(r);
			} else {
				struct pad_in r;

				report_plain(&s, &r);
				ble_send(&r);
			}
		}

		/* motors */
		K_SPINLOCK(&rumble_lock) {
			if (!in_use) {
				rumble.level[LEFT] = rumble.level[RIGHT] = 0;
			}
			rumble_step(&rumble, cable ? 5000 : battery_mv, cable ? 0 : battery_mv, now, duty);
		}
		power_motors(duty);

		/* the cable comes and goes */
		if (power_cable() != cable) {
			cable = !cable;
			if (cable && HELD(s.buttons, BTN_HOME)) {
				power_update();
			}
			cable ? (void)usb_start(mode.cable_plain) : usb_stop();
			second = now - 1000; /* look at the charging now */
		}

		/* somebody plays? */
		bool moved = s.buttons != was || s.trigger[LEFT] > 200 || s.trigger[RIGHT] > 200;

		for (int i = 0; i < 4; i++) {
			if (abs(s.stick[i / 2][i % 2] - rested[i / 2][i % 2]) > 3000) {
				moved = true;
				rested[i / 2][i % 2] = s.stick[i / 2][i % 2];
			}
		}
		active = moved ? now : active;
		if (in_use != was_in_use) {
			was_in_use = in_use;
			changed = now;
			/* nobody listens: a look every 10 ms is enough, and saves the battery */
			k_timer_start(&tick, K_MSEC(1), in_use ? K_MSEC(1) : K_MSEC(10));
		}

		/* HOME held, alone or with START */
		uint16_t both = BIT(BTN_HOME) | BIT(BTN_START);

		if ((s.buttons & both) != (was & both) || !HELD(s.buttons, BTN_HOME)) {
			held_since = now;
			long_press_done = false;
		} else if (now - held_since >= HOLD_MS && !long_press_done) {
			long_press_done = true;
			if (HELD(s.buttons, BTN_START)) {
				ble_pair_new();
			} else if (!cable) { /* on the cable the program must stay awake: it watches over the charging */
				keep_what_was_learned();
				power_off();
			}
		}
		if (!cable && (now - active > OFF_IDLE_MS || (!in_use && now - MAX(changed, active) > OFF_ALONE_MS))) {
			keep_what_was_learned();
			power_off();
		}

		if (now - second >= 1000) {
			second = now;
			look_after_power(cable, duty[LEFT] || duty[RIGHT]);
		}
		if (now - learned >= 60000 && now - active > 2000) { /* writing takes a moment: not while somebody plays */
			learned = now;
			keep_what_was_learned();
		}
		power_led(light(in_use, now - changed, now));
	}
}
