/* SPDX-License-Identifier: Apache-2.0
 * The whole loop of src/main.c on any computer: its chip, radio and cable are pretended here, and the clock runs as fast as it can.
 * sh test/run.sh */
#include <math.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#define main gamepad
#include "../src/main.c"
#undef main

static int bad, checks;
#define CHECK(what, ...) \
	do { checks++; if (!(what) && bad++ < 40) { printf("line %d, %s, at %.3f s: %s", __LINE__, story, (now_ms - began) / 1000.0, #what); printf("  " __VA_ARGS__); printf("\n"); } } while (0)

/* ---- the world around the program ---- */

enum end { STILL_ON, OFF, UPDATE, STOPPED };
static const char *story;
static uint32_t now_ms, began, fed;
static jmp_buf out;

/* what a person and a host do */
static uint16_t fingers;
static double rail = 1; /* the sensors' supply */
static bool rail_rises;
static double off_middle;
static bool wobble;
static bool between;    /* the host's rumble comes in the middle of a round */
static double lx, ly, rx, ry, lt, rt; /* -1 to 1, 0 to 1; as the module lies, so x is its second reading */
static uint32_t cell_mv;
static bool plug, computer, host, floating;

/* what the program did */
static bool led, usb_on;
static uint16_t duties[2];
static struct pad_state on_cable;
static struct pad_in on_air;
static uint32_t cable_at, air_at, led_changes, lights;
static int pairings, saves, said;
static uint8_t told_percent;

static struct { char key[16]; uint8_t value[64]; size_t len; } flash[8];

static void (*script)(uint32_t t); /* called before every look, t: ms since the start */

static void pass(uint32_t ms)
{
	CHECK(now_ms - fed < 2000, "the watchdog would have bitten");
	now_ms += ms;
}

void k_timer_start(struct k_timer *t, int first, int period) { t->period = period; }
uint32_t k_timer_status_sync(struct k_timer *t)
{
	pass(t->period);
	script(now_ms - began);
	return 1;
}
uint32_t k_uptime_get_32(void) { return now_ms; }
void k_msleep(int ms) { pass(ms); }
int printk(const char *f, ...) { said++; return 0; }

int gpio_pin_configure_dt(const struct gpio_dt_spec *p, int flags) { return 0; }
int gpio_pin_get_dt(const struct gpio_dt_spec *p) { return HELD(fingers, p->number); }

int settings_subsys_init(void) { return 0; }
static ssize_t from_flash(void *arg, void *to, size_t len) { memcpy(to, arg, len); return len; }
int settings_load_subtree(const char *tree)
{
	for (size_t i = 0; i < ARRAY_SIZE(flash); i++) {
		if (!strncmp(flash[i].key, "pad/", 4)) fake_handler(flash[i].key + 4, flash[i].len, from_flash, flash[i].value);
	}
	return 0;
}
int settings_save_one(const char *key, const void *value, size_t len)
{
	size_t i = 0;

	while (flash[i].key[0] && strcmp(flash[i].key, key)) i++;
	strcpy(flash[i].key, key);
	memcpy(flash[i].value, value, flash[i].len = len);
	saves++;
	pass(90); /* when flash has to be tidied */
	return 0;
}

void power_start(void) { led = false; fed = now_ms; }
void power_alive(void) { fed = now_ms; }
bool power_cable(void) { return plug; }
void power_led(bool on) { led_changes += on != led; led = on; }
bool power_home(void) { return HELD(fingers, BTN_HOME); }
void power_motors(const uint16_t d[2]) { duties[0] = d[0], duties[1] = d[1]; }
void power_off(void) { longjmp(out, OFF); }
void power_update(void) { longjmp(out, UPDATE); }

static double pull_down(bool front, bool press) { return front && press ? 0.2757 : front ? 0.3377 : press ? 0.6 : 1; }
void analog_start(void) { }
void analog_stop(void) { }
uint32_t analog_battery_mv(void) { return cell_mv; }
void analog_read(uint16_t v[IN_COUNT])
{
	if (wobble && now_ms - began < 800) lx = sin(now_ms / 10.0) * 0.3; /* before the loop runs, too */
	const double at[] = { ly, lx, ry, rx }, full = SUPPLY_READS * rail;

	if (rail_rises && rail < 1) rail += 0.002;
	for (int i = 0; i < 4; i++) v[IN_LX + i] = floating ? rand() % 16384 : full * (0.5 + 0.37 * at[i]) + rand() % 9;
	v[IN_LT] = floating ? rand() % 16384 : full * (0.5 + 0.17 * lt) + rand() % 9;
	v[IN_RT] = floating ? rand() % 16384 : full * (0.5 - 0.17 * rt) + rand() % 9;
	v[IN_PAIR_L] = full * pull_down(HELD(fingers, BTN_SELECT), HELD(fingers, BTN_LS));
	v[IN_PAIR_R] = full * pull_down(HELD(fingers, BTN_START), HELD(fingers, BTN_RS));
}

int ble_start(bool sinput) { return 0; }
static bool air_on, sinput_sent;
void ble_run(bool on) { air_on = on; }
bool ble_listening(void) { return host && air_on; }
bool ble_open(void) { return false; }
void ble_pair_new(void) { pairings++; }
void ble_battery(uint8_t p) { told_percent = p; }
static uint32_t turn = 8; /* ms: how often the host gives the radio a turn */
bool ble_now(void) { return ble_listening() && now_ms % turn == 0; }
bool ble_send(const void *r)
{
	if (!mode.sinput) memcpy(&on_air, r, sizeof(on_air));
	sinput_sent = mode.sinput, air_at = now_ms;
	if (between) between = false, now_ms++, rumble_from_host(255, 255, 0, 0, 0);
	return true;
}

static bool started_plain;
int usb_start(bool plain) { usb_on = true, started_plain = plain; return 0; }
void usb_stop(void) { usb_on = false; }
bool usb_in_use(void) { return usb_on && computer; }
void usb_send(const struct pad_state *s) { on_cable = *s; cable_at = now_ms; }

/* ---- running it ---- */

static uint32_t run_for;
static void (*inner)(uint32_t t);
static void until(uint32_t t)
{
	if (t >= run_for) longjmp(out, STOPPED);
	if (inner) inner(t);
}

/* One life of the program, from switching on to switching off. Flash stays from one life to the next. */
static enum end live(const char *name, uint32_t ms, void (*what)(uint32_t t))
{
	/* its own memory as after a reset */
	memset(&mode, 0, sizeof(mode)), memset(&kept, 0, sizeof(kept)), memset(&keymap, 0, sizeof(keymap)), memset(&supply, 0, sizeof(supply));
	memset(&rumble, 0, sizeof(rumble));
	battery_mv = 0, percent = 100, full = false;
	story = name, run_for = ms, inner = what, script = until;
	usb_on = air_on = false, pairings = saves = 0;
	now_ms += 1234, began = fed = now_ms, cable_at = air_at = now_ms - 100000;
	memset(&on_air, 0, sizeof(on_air)), memset(&on_cable, 0, sizeof(on_cable));

	enum end e = setjmp(out);

	if (e == STILL_ON) gamepad();
	return e;
}

static void quiet(void)
{
	fingers = 0, lx = ly = rx = ry = lt = rt = 0, cell_mv = 3900, plug = computer = floating = between = false, host = true, rail = 1;
}

/* ---- the stories ---- */

static void nothing_held(uint32_t t) { }

static void keeps_trying(uint32_t t) { fingers = t % 60000 < 300 ? BIT(BTN_A) : 0; }

static void test_sleep(void)
{
	quiet();
	host = false;
	CHECK(live("nobody there", 400000, nothing_held) == OFF && now_ms - began > 300000 && now_ms - began < 301000);
	quiet();
	CHECK(live("connected, nobody plays", 700000, nothing_held) == OFF && now_ms - began > 600000 && now_ms - began < 601000);
	host = false;
	CHECK(live("nobody there, but somebody tries", 500000, keeps_trying) == STOPPED);
	quiet();
	plug = true;
	CHECK(live("on a charger", 700000, nothing_held) == STOPPED);
}

static void stick_held(uint32_t t) { ly = t > 500 ? -1 : 0; }
static void unplugged(uint32_t t) { if (t > 660000) plug = computer = false; }
static void held_on(uint32_t t) { if (t > 5000) fingers = 0; }
static void held_on_then_tapped(uint32_t t)
{
	if (t > 4200) fingers = t > 5000 && t < 5100 ? BIT(BTN_A) : t > 6000 && t < 6100 ? BIT(BTN_B) : 0;
}
static void chord(uint32_t t) { fingers = t > 1000 ? BIT(BTN_HOME) | BIT(BTN_A) : 0; }

static void now_and_then(uint32_t t) { lx = t % 500000 < 300 ? 0.5 : 0; }
static void home_held(uint32_t t) { fingers = t > 1000 ? BIT(BTN_HOME) : 0; }
static void home_and_start(uint32_t t) { fingers = t > 1000 && t < 6000 ? BIT(BTN_HOME) | BIT(BTN_START) : 0; }

static void test_on_off(void)
{
	quiet();
	CHECK(live("a stick moved every 8 minutes", 3600000, now_and_then) == STOPPED, "it must not go off");
	quiet();
	CHECK(live("HOME held", 10000, home_held) == OFF && now_ms - began >= 4000 && now_ms - began < 4150 && !air_on, "and the host is told");
	quiet();
	fingers = BIT(BTN_HOME);
	CHECK(live("HOME held for five seconds to switch it on", 9000, held_on) == STOPPED);
	quiet();
	memset(flash, 0, sizeof(flash));
	fingers = BIT(BTN_HOME) | BIT(BTN_SELECT);
	CHECK(live("HOME and SELECT to switch it on, then A, then B", 9000, held_on_then_tapped) == STOPPED && keymap.keys.acts_as[BTN_A] == BTN_A);
	quiet();
	CHECK(live("HOME and A held, as for Steam", 10000, chord) == STOPPED);
	quiet();
	CHECK(live("a stick held for 25 minutes", 1500000, stick_held) == STOPPED, "a long drive");
	quiet();
	CHECK(live("a stick held for ever", 2400000, stick_held) == OFF && now_ms - began > 1800000, "a book lies on it");
	quiet();
	plug = computer = true;
	CHECK(live("eleven minutes' pause on the cable, then it goes out", 700000, unplugged) == STOPPED);
	quiet();
	plug = true;
	CHECK(live("HOME held on the cable", 10000, home_held) == STOPPED);
	quiet();
	CHECK(live("HOME and START held", 10000, home_and_start) == STOPPED && pairings == 1, "%d", pairings);
	quiet();
	fingers = BIT(BTN_HOME), plug = true;
	CHECK(live("HOME held, then the cable", 10000, nothing_held) == UPDATE);
}

static void dip(uint32_t t) { cell_mv = t > 5000 && t < 6500 ? 3000 : 3600; lx = t % 1000 < 500; }
static void runs_out(uint32_t t) { cell_mv = 3400 - t / 100; fingers = t / 200 % 2 ? BIT(BTN_A) : 0; }

static void test_battery(void)
{
	quiet();
	CHECK(live("a dip of 1.5 s, as from both motors", 20000, dip) == STOPPED);
	quiet();
	CHECK(live("the battery runs out while playing", 60000, runs_out) == OFF && cell_mv < BATTERY_OFF_MV && cell_mv > 3150, "%u mV", cell_mv);
	quiet();
	plug = true;
	CHECK(live("empty, on the cable", 60000, runs_out) == STOPPED);
	quiet();
	cell_mv = 3100;
	CHECK(live("switched on with an empty battery", 60000, nothing_held) == OFF && now_ms - began < 4500);
	quiet();
	cell_mv = 0, plug = computer = true;
	CHECK(live("no battery at all, on a computer", 60000, nothing_held) == STOPPED && usb_in_use());
}

static int gaps, wrong_state;
static void cable_dance(uint32_t t)
{
	static uint32_t both_silent;

	fingers = t % 400 < 200 ? BIT(BTN_B) : 0;
	ly = 1;
	plug = computer = t / 3000 % 2;
	if (t > 300) {
		CHECK(!(usb_in_use() && air_on) || t % 3000 < 5, "one way at a time");
		CHECK(usb_on == plug || t % 3000 < 5, "USB runs while the cable is in, and only then");
		both_silent = now_ms - cable_at > 12 && now_ms - air_at > 12 ? both_silent + 1 : 0;
		gaps += both_silent > 15;
		/* what the host in charge saw last is what the finger does, except right at a change */
		if (t % 200 > 60 && t % 3000 > 100) {
			bool b = now_ms - cable_at < 5 ? HELD(on_cable.buttons, BTN_B) : (on_air.buttons & 2);

			wrong_state += b != HELD(fingers, BTN_B);
		}
	}
}
static void rumbles(uint32_t t)
{
	if (t == 1000) rumble_from_host(200, 100, 0, 0, 0);
	if (t == 1100) CHECK(duties[0] && duties[1]);
	if (t == 1500) host = false;
	if (t == 1505) CHECK(!duties[0] && !duties[1], "no host, no rumble");
	if (t == 3000) host = true;
	if (t > 3000) CHECK(!duties[0], "and it doesn't come back by itself");
}
static void in_between(uint32_t t)
{
	static uint32_t ran;

	ran = t < 1000 ? 0 : ran + !!duties[0];
	if (t % 3000 == 1000) between = true;
	if (t % 3000 == 2999) {
		CHECK(ran > 1900, "every message counts: %u ms", ran);
		ran = 0;
	}
}
static void plain_motors(uint32_t t)
{
	struct pad_rumble r = { .which = PAD_MOTOR_STRONG, .strong = 100, .weak = 100, .time = 50 };

	if (t == 1000) rumble_plain(&r);
	if (t == 1200) CHECK(duties[0] && !duties[1], "the strong motor is the left one: %u %u", duties[0], duties[1]);
	if (t == 2000) r.which = PAD_MOTOR_WEAK, rumble_plain(&r);
	if (t == 2200) CHECK(!duties[0] && duties[1]);
}
static void falling(uint32_t t)
{
	cell_mv = t < 60000 ? 4000 - t / 100 : 3350;
	if (t % 2000 == 0) rumble_from_host(255, 255, 0, 0, 0);
	if (t > 178000) CHECK(!duties[0] && !duties[1], "the motors rest once the battery is low: it is taken for %u mV", battery_mv);
	if (t > 2000 && t < 20000 && t % 2000 > 10) CHECK(duties[0]);
	if (t > 178000) CHECK(told_percent < 15, "and the host hears it: %u", told_percent);
}
static void comes_and_goes(uint32_t t) { host = t % 20000 < 15000; fingers = t / 100 % 2; lx = t % 1000 / 1000.0; }

static void test_hosts(void)
{
	quiet();
	CHECK(live("the cable comes and goes during play", 120000, cable_dance) == STOPPED && !gaps && !wrong_state, "%d gaps, %d wrong", gaps, wrong_state);
	quiet();
	CHECK(live("the host goes away while it rumbles", 10000, rumbles) == STOPPED);
	quiet();
	CHECK(live("rumble comes in the middle of a round", 300000, in_between) == STOPPED);
	quiet();
	CHECK(live("one motor, then the other", 4000, plain_motors) == STOPPED);
	quiet();
	CHECK(live("it rumbles while the battery runs down", 180000, falling) == STOPPED);
	quiet();
	CHECK(live("the link drops three times a minute", 600000, comes_and_goes) == STOPPED);
}

/* hands that change what a button does: HOME + SELECT, then tap X, tap A */
static void change_x(uint32_t t)
{
	fingers = t > 500 && t < 4000 ? BIT(BTN_HOME) | BIT(BTN_SELECT) : t > 4500 && t < 4600 ? BIT(BTN_X) : t > 5000 && t < 5100 ? BIT(BTN_A) : t > 6000 ? BIT(BTN_X) : 0;
	if (t > 3600 && t < 5990) CHECK(!on_air.buttons, "the host sees none of it");
	if (t > 6050) CHECK(on_air.buttons == 1, "X is A now: %x", on_air.buttons);
}
static void x_held(uint32_t t) { fingers = t > 100 ? BIT(BTN_X) : 0; if (t > 200) CHECK(on_air.buttons == (mode.sinput ? 0 : 1), "%x", on_air.buttons); }
static void x_own(uint32_t t) { fingers = t < 100 ? BIT(BTN_DOWN) : t > 300 ? BIT(BTN_X) : 0; if (t > 400) CHECK(on_air.buttons == 8, "%x", on_air.buttons); }

static uint32_t taps, seen, neither;
static void quick_taps(uint32_t t)
{
	static uint16_t was;
	static const uint8_t which[] = { BTN_A, BTN_B, BTN_X, BTN_Y, BTN_L, BTN_R };
	uint32_t k = t / 170, b = which[k % 6];

	if (t > 1000 && t % 170 == 0) taps++;
	fingers = t > 1000 && t % 170 < 20 ? BIT(b) : 0;
	if (on_air.buttons && on_air.buttons != was) seen++;
	neither += !!(on_air.buttons & (on_air.buttons - 1)); /* never two at once */
	was = on_air.buttons;
}

static void test_slow_host(void)
{
	quiet();
	turn = 50;
	CHECK(live("taps of 20 ms, a turn every 50", 60000, quick_taps) == STOPPED && taps > 300 && seen == taps && !neither, "%u taps, %u seen, %u", taps, seen, neither);
	turn = 8;
}

static void test_changed_buttons(void)
{
	memset(flash, 0, sizeof(flash));
	quiet();
	CHECK(live("X made to act as A", 8000, change_x) == STOPPED && saves == 1);
	quiet();
	CHECK(live("switched on again", 2000, x_held) == STOPPED);
	quiet();
	fingers = BIT(BTN_DOWN);
	CHECK(live("d-pad down held while switching on", 2000, x_own) == STOPPED);
	quiet();
	memcpy(flash[0].value, (uint8_t[64]){ 0 }, 64);
	CHECK(live("the map in flash is all zeros", 2000, nothing_held) == STOPPED && keymap.keys.acts_as[BTN_X] == BTN_X);
}

/* the sticks are shown: the light is steady until both are done, then they are right */
static void lesson_hands(uint32_t t)
{
	fingers = t < 300 ? BIT(BTN_RIGHT) : 0;
	lx = rx = t > 1000 && t < 2000 ? -1 : t > 6000 ? -1 : 0; /* this module counts the other way round */
	ly = ry = t > 3000 && t < 4000 ? -1 : 0;
	if (t > 100 && t < 3300) CHECK(led, "the light stays on");
	if (t > 500 && t < 3300) CHECK(on_air.left_x == 0x8000 && on_air.left_y == 0x8000, "%x %x", on_air.left_x, on_air.left_y);
	if (t > 6100) CHECK(on_air.left_x > 0xF000 && on_air.right_x > 0xF000, "right is right: %x %x", on_air.left_x, on_air.right_x);
}
static void lesson_left(uint32_t t)
{
	fingers = t < 300 ? BIT(BTN_RIGHT) : 0;
	lx = t > 1000 && t < 2000;
	if (t > 62000) lx = -1;
	if (t > 62100) CHECK(on_air.left_x > 0xF000, "as it was before: %x", on_air.left_x);
}
static void lesson_alone(uint32_t t)
{
	fingers = t < 300 ? BIT(BTN_RIGHT) : 0;
	lx = rx = t > 1000 && t < 2000 ? -1 : 0;
	ly = ry = t > 3000 && t < 4000 ? -1 : 0;
	if (t > 300 && t < 3300) CHECK(led);
	if (t > 4000 && t < 4030) lights = led_changes;
	if (t > 6900) CHECK(led_changes > lights, "the lesson is over");
}
static void after_lesson(uint32_t t) { lx = t > 500 ? -1 : 0; if (t > 600) CHECK(on_air.left_x > 0xF000, "%x", on_air.left_x); }

static void lesson_straight(uint32_t t)
{
	fingers = t < 300 ? BIT(BTN_RIGHT) : 0;
	lx = rx = t > 1000 && t < 2000 ? 1 : t > 6000 ? 1 : 0;
	ly = ry = t > 3000 && t < 4000 ? -1 : 0;
	if (t > 6100) CHECK(on_air.left_x > 0xF000 && on_air.right_x > 0xF000, "right is right: %x %x", on_air.left_x, on_air.right_x);
}

static void test_lesson(void)
{
	memset(flash, 0, sizeof(flash));
	quiet();
	fingers = BIT(BTN_RIGHT);
	CHECK(live("the sticks are shown", 8000, lesson_hands) == STOPPED);
	memset(flash, 0, sizeof(flash));
	quiet();
	fingers = BIT(BTN_RIGHT), host = false;
	CHECK(live("the sticks are shown, no host there yet", 7000, lesson_alone) == STOPPED);
	quiet();
	CHECK(live("and remembered", 3000, after_lesson) == STOPPED);
	quiet();
	fingers = BIT(BTN_RIGHT);
	CHECK(live("a second lesson is left half way", 64000, lesson_left) == STOPPED);
	quiet();
	CHECK(live("and did no harm", 3000, after_lesson) == STOPPED);
	quiet();
	fingers = BIT(BTN_RIGHT);
	CHECK(live("another module, which counts the right way, is shown", 8000, lesson_straight) == STOPPED);
}

static void bench_then_wired(uint32_t t) { fingers = t % 3000 < 50 ? BIT(BTN_A) : 0; }
static void wired_sticks(uint32_t t)
{
	lx = t > 1000 ? sin(t / 300.0) : 0, ly = t > 1000 ? cos(t / 300.0) : 0;
	if (t > 30000 && t < 60000) CHECK(hypot(on_air.left_x - 32768.0, on_air.left_y - 32768.0) > 30000, "the edge is the edge: %x %x", on_air.left_x, on_air.left_y);
	if (t > 61000) lx = ly = 0;
	if (t > 62000) CHECK(on_air.left_x == 0x8000 && on_air.left_y == 0x8000, "and the middle the middle: %x %x", on_air.left_x, on_air.left_y);
}

static void kept_sticks(uint16_t reach)
{
	struct calibration c = { 0 };

	for (int i = 0; i < 2; i++) {
		c.stick[i] = (struct stick_cal){ .centre = { 8192, 8192 }, .home = { 8192, 8192 }, .reach = { { reach, reach }, { reach, reach } } };
	}
	memset(flash, 0, sizeof(flash));
	strcpy(flash[0].key, "pad/cal");
	memcpy(flash[0].value, &c, flash[0].len = sizeof(c));
}
static void short_of_edge(uint32_t t) { lx = t > 500; if (t > 600) CHECK(on_air.left_x > 0xF000, "%x", on_air.left_x); }
static void no_hair_trigger(uint32_t t) { lx = t > 500 ? 0.15 : 0; if (t > 600) CHECK(on_air.left_x > 0x8800 && on_air.left_x < 0xB000, "%x", on_air.left_x); }

static void thumb(uint32_t t) { lx = t < 1500 ? 0.15 : 0; if (t > 2000) CHECK(on_air.left_x == 0x8000, "%x", on_air.left_x); }
static void slow_rail(uint32_t t) { if (t > 200) CHECK(on_air.left_x == 0x8000 && on_air.left_y == 0x8000 && on_air.right_x == 0x8000, "%x", on_air.left_x); }
static void held_still(uint32_t t)
{
	lt = (t > 12000 && t < 27000) || (t > 28000 && t < 29000) ? 1 : 0;
	if (t > 12600 && t < 27000) CHECK(on_air.left_trigger > 1000, "held is held: %u", on_air.left_trigger);
	if ((t > 27600 && t < 28000) || t > 29600) CHECK(on_air.left_trigger == 0, "let go is let go: %u", on_air.left_trigger);
}
static void pulled_twice(uint32_t t)
{
	lt = t < 1000 || (t > 3000 && t < 4000) || (t > 20000 && t < 21000) ? 1 : 0;
	if ((t > 16000 && t < 20000) || t > 21600) CHECK(on_air.left_trigger == 0, "let go is let go: %u", on_air.left_trigger);
	if (t > 20600 && t < 21000) CHECK(on_air.left_trigger > 1000, "and a pull is a pull: %u", on_air.left_trigger);
}
static void moved_at_first(uint32_t t) { lx = t < 800 ? sin(t / 10.0) * 0.3 : off_middle; }
static void off_middle_rests(uint32_t t) { lx = off_middle; if (t > 200) CHECK(on_air.left_x == 0x8000, "%x", on_air.left_x); }
static void first_pull(uint32_t t)
{
	lt = t < 1000 || (t > 20000 && t < 21000) ? 1 : 0;
	if (t > 13000 && t < 20000) CHECK(on_air.left_trigger == 0, "let go is let go: %u", on_air.left_trigger);
	if (t > 20600 && t < 21000) CHECK(on_air.left_trigger > 1000, "and a pull is a pull: %u", on_air.left_trigger);
	if (t > 21600) CHECK(on_air.left_trigger == 0);
}
static void drive(uint32_t t) { lx = sin(t / 200.0), ly = cos(t / 200.0), lt = t / 500 % 2; if (t > 59000) lx = ly = lt = 0; }
static void drive_then_off(uint32_t t) { drive(t < 59000 ? t % 50000 : 59001); fingers = t > 30000 ? BIT(BTN_HOME) : 0; }

/* what was learned is written down: a minute later while nobody plays, or when it is switched off */
static void test_learning(void)
{
	memset(flash, 0, sizeof(flash));
	quiet();
	CHECK(live("two minutes of play", 64000, drive) == STOPPED && saves == 1, "%d", saves);
	quiet();
	lx = 0.15;
	CHECK(live("a thumb lies on the stick while it starts", 5000, thumb) == STOPPED);
	quiet();
	CHECK(live("the same gamepad later", 100000, nothing_held) == STOPPED && saves == 0, "nothing new, nothing written: %d", saves);
	memset(flash, 0, sizeof(flash));
	quiet();
	CHECK(live("half a minute of play, then off", 60000, drive_then_off) == OFF && saves == 1, "%d", saves);
	memset(flash, 0, sizeof(flash));
	quiet();
	rail = 0.9, rail_rises = true;
	CHECK(live("the sensors' supply comes slowly", 3000, slow_rail) == STOPPED);
	rail_rises = false;
	memset(flash, 0, sizeof(flash));
	quiet();
	lt = 1;
	CHECK(live("the very first start, with a trigger held", 23000, first_pull) == STOPPED);
	memset(flash, 0, sizeof(flash));
	quiet();
	lt = 1;
	CHECK(live("the same, and pulled again at once", 23000, pulled_twice) == STOPPED);
	memset(flash, 0, sizeof(flash));
	quiet();
	CHECK(live("the first pull ever is held for 15 s", 31000, held_still) == STOPPED);
	/* its middle isn't the middle, and it moves while the gamepad starts for the first time */
	memset(flash, 0, sizeof(flash));
	quiet();
	off_middle = 0.12, wobble = true;
	CHECK(live("a stick that moves during the first start", 70000, moved_at_first) == STOPPED);
	wobble = false;
	quiet();
	lx = off_middle;
	CHECK(live("and the next start", 3000, off_middle_rests) == STOPPED);
}

/* ---- the four modes, and the light ---- */

static void test_modes(void)
{
	static const struct { enum button b; bool sinput, plain; } way[] = { { BTN_B, 1, 0 }, { BTN_X, 1, 1 }, { BTN_A, 0, 1 }, { BTN_Y, 0, 0 } };

	memset(flash, 0, sizeof(flash));
	for (int i = 0; i < 4; i++) {
		quiet();
		fingers = BIT(way[i].b);
		CHECK(live("a mode is chosen", 500, nothing_held) == STOPPED && sinput_sent == way[i].sinput && saves == 1);
		quiet();
		plug = computer = true;
		CHECK(live("and kept", 500, nothing_held) == STOPPED && mode.sinput == way[i].sinput && started_plain == way[i].plain && !saves);
	}
}

static uint32_t lit_ms, flashes;
static void watch_light(uint32_t t)
{
	static bool was;

	if (t < 15000) lit_ms = flashes = 0;
	lit_ms += led, flashes += led && !was;
	was = led;
}

static void test_light(void)
{
	quiet();
	CHECK(live("playing", 45000, watch_light) == STOPPED && !lit_ms, "dark: %u", lit_ms);
	quiet();
	cell_mv = 3650;
	CHECK(live("battery low", 45000, watch_light) == STOPPED && flashes >= 19 && flashes <= 21, "two flashes every 3 s: %u", flashes);
	quiet();
	plug = true, host = false;
	CHECK(live("charging", 45000, watch_light) == STOPPED && flashes >= 14 && flashes <= 16, "slow and even: %u", flashes);
	quiet();
	plug = true, host = false, cell_mv = 4190;
	CHECK(live("charged", 45000, watch_light) == STOPPED && !flashes && lit_ms > 2900, "steady: %u %u", flashes, lit_ms);
	quiet();
	host = false;
	CHECK(live("looking for its host", 45000, watch_light) == STOPPED && flashes >= 29 && flashes <= 31, "once a second: %u", flashes);
}

static void test_bench(void)
{
	memset(flash, 0, sizeof(flash));
	quiet();
	plug = computer = floating = true;
	CHECK(live("ten minutes on the bench without sticks", 600000, bench_then_wired) == STOPPED);
	quiet();
	fingers = BIT(BTN_SELECT);
	CHECK(live("the sticks plugged in, SELECT held", 65000, wired_sticks) == STOPPED);

	/* another stick: its predecessor moved further */
	kept_sticks(8900);
	quiet();
	fingers = BIT(BTN_SELECT);
	CHECK(live("a new stick with less travel, SELECT held", 2500, short_of_edge) == STOPPED);
	kept_sticks(3);
	quiet();
	CHECK(live("what flash says about the sticks is nonsense", 2500, no_hair_trigger) == STOPPED);
}

/* a monkey plays, and whatever it did, letting go of everything brings rest */
static void monkey(uint32_t t)
{
	uint32_t round = t % 30000;

	if (round < 20000) {
		if (rand() % 40 == 0) fingers ^= BIT(rand() % BTN_COUNT);
		if (rand() % 20 == 0) lx = rand() % 2001 / 1000.0 - 1, ly = rand() % 2001 / 1000.0 - 1, rx = lx * ly, ry = ly;
		if (rand() % 30 == 0) lt = rand() % 1001 / 1000.0, rt = rand() % 1001 / 1000.0;
		if (rand() % 900 == 0) plug = !plug;
		if (rand() % 900 == 0) computer = !computer;
		if (rand() % 900 == 0) host = !host;
		if (rand() % 500 == 0) rumble_from_host(rand(), rand(), rand() % 3000, rand() % 3000, rand() % 256);
	} else {
		quiet();
		if (round > 25000) CHECK(!on_air.buttons && on_air.hat == PAD_HAT_NONE && !duties[0] && !duties[1], "buttons %x hat %x", on_air.buttons, on_air.hat);
	}
}
static void monkey_hands_only(uint32_t t) { bool h = host; monkey(t); fingers &= ~BIT(BTN_HOME); host = h; plug = false; host = true; }

static void test_monkey(void)
{
	memset(flash, 0, sizeof(flash));
	for (int i = 0; i < 150; i++) {
		quiet();
		enum end e = live("a monkey plays", 300000, i % 2 ? monkey : monkey_hands_only);

		CHECK(e == STOPPED || e == OFF || e == UPDATE);
		/* and then it damages what was kept */
		if (i % 3 == 0) for (size_t f = 0; f < ARRAY_SIZE(flash); f++) if (flash[f].len) flash[f].value[rand() % flash[f].len] = rand();
		if (i % 7 == 0) for (size_t f = 0; f < ARRAY_SIZE(flash); f++) if (flash[f].len) flash[f].len = rand() % 64;
	}
}

int main(void)
{
	now_ms = UINT32_MAX - 200000; /* the clock goes round after 49 days: here within the first minutes */
	test_sleep();
	test_on_off();
	test_battery();
	test_hosts();
	test_slow_host();
	test_changed_buttons();
	test_lesson();
	test_bench();
	test_learning();
	test_modes();
	test_light();
	test_monkey();
	printf("%d checks of the whole loop, %d wrong\n", checks, bad);
	return bad != 0;
}
