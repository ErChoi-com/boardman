/* SPDX-License-Identifier: Apache-2.0
 * What BabbleSim's chip doesn't have, pretended: the switch chip with its voltages, power, the motors and the cable. And the hands on the gamepad. */
#include <math.h>
#include "script.h"
#include "analog.h"
#include "logic.h"
#include "power.h"
#include "usb.h"
#include "NRF_GPIO.h"

static uint16_t fingers;
static double stick[4], pull[2]; /* left x, y, right x, y; left, right */
static int cable;                /* 0 none, 1 a charger, 2 a computer */
static uint32_t cell = 3900, fed;

static const char names[] = "A B X Y L R SELECT START HOME LS RS UP DOWN LEFT RIGHT";

static int button(const char *name)
{
	const char *p = names;

	for (int i = 0; i < BTN_COUNT; i++, p = strchr(p, ' ') + 1) {
		size_t n = strcspn(p, " ");

		if (strlen(name) == n && !strncmp(p, name, n)) {
			return i;
		}
	}
	bs_trace_error_line("no button %s\n", name);
	return 0;
}

static void act(char *w[])
{
	if (!strcmp(w[0], "+") || !strcmp(w[0], "-")) {
		int b = button(w[1]);

		WRITE_BIT(fingers, b, w[0][0] == '+');
		if (b < 15 && b != BTN_SELECT && b != BTN_START && b != BTN_LS && b != BTN_RS) {
			nrf_gpio_test_change_pin_level(0, b, w[0][0] == '-');
		}
	} else if (!strcmp(w[0], "stick")) {
		stick[atoi(w[1]) * 2] = atof(w[2]), stick[atoi(w[1]) * 2 + 1] = atof(w[3]);
	} else if (!strcmp(w[0], "pull")) {
		pull[atoi(w[1])] = atof(w[2]);
	} else if (!strcmp(w[0], "cable")) {
		cable = atoi(w[1]);
	} else if (!strcmp(w[0], "cell")) {
		cell = atoi(w[1]);
	} else {
		bs_trace_error_line("what is %s?\n", w[0]);
	}
}

static uint32_t next_ms;
static char *next[10];
static bool more;

static void hands(void *a, void *b, void *c)
{
	while (more) {
		k_sleep(K_TIMEOUT_ABS_MS(next_ms));
		act(next);
		more = script_line(&next_ms, next);
	}
}
static K_THREAD_STACK_DEFINE(hands_stack, 2048);
static struct k_thread hands_thread;

static void end(const char *how)
{
	printk("%s\n", how);
	bs_trace_silent_exit(0);
}

/* ---- power ---- */

static void dog(struct k_timer *t)
{
	if ((int32_t)(k_uptime_get_32() - fed) > 2000) { /* in here the clock may be a little behind */
		end("THE WATCHDOG HAD TO RESTART IT");
	}
}
static K_TIMER_DEFINE(dog_timer, dog, NULL);

void power_start(void)
{
	for (int i = 0; i < 15; i++) {
		if (i != BTN_SELECT && i != BTN_START && i != BTN_LS && i != BTN_RS) {
			nrf_gpio_test_change_pin_level(0, i, true);
		}
	}
	for (more = script_line(&next_ms, next); more && !next_ms; more = script_line(&next_ms, next)) {
		act(next);
	}
	k_thread_create(&hands_thread, hands_stack, K_THREAD_STACK_SIZEOF(hands_stack), hands, NULL, NULL, NULL, K_HIGHEST_THREAD_PRIO, 0, K_NO_WAIT);
	fed = k_uptime_get_32();
	k_timer_start(&dog_timer, K_MSEC(100), K_MSEC(100));
	k_msleep(5);
}

void power_alive(void) { fed = k_uptime_get_32(); }
bool power_cable(void) { return cable; }
void power_led(bool on) { }
bool power_home(void) { k_busy_wait(8); return HELD(fingers, BTN_HOME); }

void power_motors(const uint16_t duty[2])
{
	static bool was[2];

	if (was[0] != !!duty[0] || was[1] != !!duty[1]) {
		was[0] = duty[0], was[1] = duty[1];
		printk("motors %d %d\n", was[0], was[1]);
	}
}

void power_off(void)
{
	power_motors((uint16_t[2]){ 0, 0 });
	for (uint32_t began = k_uptime_get_32(); power_home() && k_uptime_get_32() - began < 30000;) {
		power_alive();
		k_msleep(10);
	}
	end("off");
	CODE_UNREACHABLE;
}

void power_update(void)
{
	end("a drive now");
	CODE_UNREACHABLE;
}

/* ---- voltages ---- */

static double down(bool front, bool press) { return front && press ? 0.2757 : front ? 0.3377 : press ? 0.6 : 1; }
void analog_start(void) { }
void analog_stop(void) { }
uint32_t analog_battery_mv(void) { return cell; }
void analog_read(uint16_t v[IN_COUNT])
{
	const double at[] = { stick[1], stick[0], stick[3], stick[2] }; /* the sticks lie a quarter turn round */

	k_usleep(400);
	for (int i = 0; i < 4; i++) {
		v[IN_LX + i] = (double)SUPPLY_READS * (0.5 + 0.37 * at[i]) + nsi_host_random() % 9;
	}
	v[IN_LT] = (double)SUPPLY_READS * (0.5 + 0.17 * pull[0]) + nsi_host_random() % 9;
	v[IN_RT] = (double)SUPPLY_READS * (0.5 - 0.17 * pull[1]) + nsi_host_random() % 9;
	v[IN_PAIR_L] = (double)SUPPLY_READS * down(HELD(fingers, BTN_SELECT), HELD(fingers, BTN_LS));
	v[IN_PAIR_R] = (double)SUPPLY_READS * down(HELD(fingers, BTN_START), HELD(fingers, BTN_RS));
}

/* ---- the cable: a computer sets the gamepad up 300 ms after the plug went in ---- */

static uint32_t usb_since;
static bool usb_on;
static uint16_t usb_told;

int usb_start(bool plain) { usb_on = true, usb_since = k_uptime_get_32(), usb_told = 0; return 0; }
void usb_stop(void) { usb_on = false; }
bool usb_in_use(void) { return usb_on && cable == 2 && k_uptime_get_32() - usb_since > 300; }
void usb_send(const struct pad_state *s)
{
	if (s->buttons != usb_told) {
		usb_told = s->buttons;
		printk("cable in %04x\n", usb_told);
	}
}
