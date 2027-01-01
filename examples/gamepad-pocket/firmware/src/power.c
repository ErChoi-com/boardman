/* SPDX-License-Identifier: Apache-2.0 */
#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/hwinfo.h>
#include <zephyr/drivers/pwm.h>
#include <zephyr/drivers/sensor.h>
#include <zephyr/drivers/watchdog.h>
#include <zephyr/sys/poweroff.h>
#include <zephyr/sys/reboot.h>
#include <hal/nrf_power.h>
#include "logic.h"
#include "power.h"

#define PINS DT_PATH(zephyr_user)
static const struct gpio_dt_spec led = GPIO_DT_SPEC_GET(PINS, led_gpios);
static const struct gpio_dt_spec sensors_on = GPIO_DT_SPEC_GET(PINS, sensors_on_gpios);
static const struct gpio_dt_spec charge_off = GPIO_DT_SPEC_GET(PINS, charge_off_gpios);
static const struct gpio_dt_spec home = GPIO_DT_SPEC_GET(PINS, home_gpios);
static const struct pwm_dt_spec motor[2] = { PWM_DT_SPEC_GET_BY_IDX(PINS, 0), PWM_DT_SPEC_GET_BY_IDX(PINS, 1) };
static const struct device *const dog = DEVICE_DT_GET(DT_NODELABEL(wdt0));

void power_start(void)
{
	static const struct wdt_timeout_cfg two_seconds = { .window.max = 2000, .flags = WDT_FLAG_RESET_SOC };

	gpio_pin_configure_dt(&led, GPIO_OUTPUT_ACTIVE);
	gpio_pin_configure_dt(&charge_off, GPIO_OUTPUT_ACTIVE);
	gpio_pin_configure_dt(&sensors_on, GPIO_OUTPUT_ACTIVE);
	wdt_install_timeout(dog, &two_seconds);
	wdt_setup(dog, WDT_OPT_PAUSE_HALTED_BY_DBG);
	k_msleep(2); /* until the sensors have their supply: 1 ms, doubled */
}

void power_alive(void)
{
	wdt_feed(dog, 0);
}

bool power_cable(void)
{
	return nrf_power_usbregstatus_vbusdet_get(NRF_POWER);
}

int power_chip_celsius(void)
{
	static const struct device *const t = DEVICE_DT_GET(DT_NODELABEL(temp));
	struct sensor_value v;

	if (sensor_sample_fetch(t) || sensor_channel_get(t, SENSOR_CHAN_DIE_TEMP, &v)) {
		return -100; /* unknown counts as too cold */
	}
	return v.val1;
}

void power_charge(bool allow)
{
	gpio_pin_set_dt(&charge_off, !allow);
}

void power_led(bool on)
{
	gpio_pin_set_dt(&led, on);
}

void power_motors(const uint16_t duty[2])
{
	static uint16_t was[2];

	for (int m = 0; m < 2; m++) {
		if (duty[m] != was[m]) {
			was[m] = duty[m];
			pwm_set_pulse_dt(&motor[m], motor[m].period * duty[m] / 1000);
		}
	}
}

void power_off(void)
{
	power_motors((uint16_t[2]){ 0, 0 });
	power_charge(false);
	gpio_pin_set_dt(&sensors_on, 0);
	power_led(false);
	/* HOME would wake it at once, so wait until it is let go. With a cable plugged in meanwhile, it's an update. */
	while (gpio_pin_get_dt(&home) > 0) {
		power_alive();
		k_msleep(10);
		if (power_cable()) {
			power_update();
		}
	}
	k_msleep(20);
	gpio_pin_interrupt_configure_dt(&home, GPIO_INT_LEVEL_ACTIVE);
	hwinfo_clear_reset_cause();
	sys_poweroff();
}

void power_update(void)
{
	nrf_power_gpregret_set(NRF_POWER, 0, 0x57); /* the start program's word for "be a drive" */
	sys_reboot(SYS_REBOOT_WARM);
}
