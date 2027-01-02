/* SPDX-License-Identifier: Apache-2.0 */
#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/hwinfo.h>
#include <zephyr/drivers/pwm.h>
#include <zephyr/drivers/watchdog.h>
#include <zephyr/sys/poweroff.h>
#include <zephyr/sys/reboot.h>
#include <hal/nrf_gpio.h>
#include <hal/nrf_power.h>
#include "analog.h"
#include "power.h"

#define PINS DT_PATH(zephyr_user)
/* HOME pulls this line to ground, and the light hangs between it and 3.3 V. So the chip may only ever pull it down or let go. */
static const struct gpio_dt_spec home = GPIO_DT_SPEC_GET(PINS, home_gpios);
static const struct gpio_dt_spec supply = GPIO_DT_SPEC_GET(PINS, supply_gpios); /* the radio board's 3.3 V for everything else */
static bool lit;
static const struct pwm_dt_spec motor[2] = { PWM_DT_SPEC_GET_BY_IDX(PINS, 0), PWM_DT_SPEC_GET_BY_IDX(PINS, 1) };
static const struct device *const dog = DEVICE_DT_GET(DT_NODELABEL(wdt0));

#define HOME_PIN NRF_DT_GPIOS_TO_PSEL(PINS, home_gpios)
static void line(bool down)
{
	/* What it drives is always "low", so the only question is whether it drives. Not nrf_gpio_pin_dir_set: that takes the pull-up off too, and
	 * then the line only rises to 2 V through the light, which the chip may still read as pressed. */
	uint32_t pin = HOME_PIN;
	NRF_GPIO_Type *port = nrf_gpio_pin_port_decode(&pin);

	if (down) {
		nrf_gpio_port_dir_output_set(port, BIT(pin));
	} else {
		nrf_gpio_port_dir_input_set(port, BIT(pin));
	}
}

/* The chip runs on its own regulator, which gives 1.8 V unless a word in its settings says 3.3 V. The factory's start program writes that
 * word; on a board where nobody did, do it now. */
static void three_volts(void)
{
	uint32_t word = NRF_UICR->REGOUT0;

	if (!(NRF_POWER->MAINREGSTATUS & POWER_MAINREGSTATUS_MAINREGSTATUS_Msk) || (word & UICR_REGOUT0_VOUT_Msk) != UICR_REGOUT0_VOUT_Msk) {
		return;
	}
	NRF_NVMC->CONFIG = NVMC_CONFIG_WEN_Wen;
	while (!NRF_NVMC->READY) {
	}
	NRF_UICR->REGOUT0 = (word & ~UICR_REGOUT0_VOUT_Msk) | UICR_REGOUT0_VOUT_3V3;
	while (!NRF_NVMC->READY) {
	}
	NRF_NVMC->CONFIG = NVMC_CONFIG_WEN_Ren;
	if (NRF_UICR->REGOUT0 != word) { /* it took: the regulator looks at it at the next start */
		sys_reboot(SYS_REBOOT_WARM);
	}
}

void power_start(void)
{
	static const struct wdt_timeout_cfg two_seconds = { .window.max = 2000, .flags = WDT_FLAG_RESET_SOC };

	three_volts();
	gpio_pin_configure_dt(&supply, GPIO_OUTPUT_ACTIVE);
	gpio_pin_configure(home.port, home.pin, GPIO_INPUT | GPIO_PULL_UP);
	nrf_gpio_pin_clear(HOME_PIN);
	wdt_install_timeout(dog, &two_seconds);
	wdt_setup(dog, WDT_OPT_PAUSE_HALTED_BY_DBG);
	/* Nordic's driver may take the stop that comes with a first full-power kick for the end of the slower run after it, and then the motor stays at
	 * full power. So the generator runs once here, with pulses of 0.06 us that no motor feels. */
	pwm_set_pulse_dt(&motor[0], 63);
	k_msleep(5); /* until the sensors have their supply */
	pwm_set_pulse_dt(&motor[0], 0);
}

void power_alive(void)
{
	wdt_feed(dog, 0);
}

bool power_cable(void)
{
	return nrf_power_usbregstatus_vbusdet_get(NRF_POWER);
}

bool power_home(void)
{
	line(false);
	k_busy_wait(8); /* the line goes up through the light first, then through 13 k: 2 us */
	bool held = !gpio_pin_get_raw(home.port, home.pin);

	line(lit);
	return held;
}

void power_led(bool on)
{
	lit = on;
	line(on);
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
	power_led(false);
	/* HOME would wake it at once, so wait until it is let go. With a cable plugged in meanwhile, it's an update. */
	bool stuck = false;

	for (int n = 0; power_home() && !stuck; n++) {
		stuck = n > 3000; /* half a minute: something lies on it. Then sleep, and wake when it is let go */
		power_alive();
		k_msleep(10);
		if (power_cable()) {
			power_update();
		}
	}
	k_msleep(20);
	analog_stop();
	gpio_pin_set_dt(&supply, 0);
	gpio_pin_configure_dt(&home, GPIO_INPUT);
	gpio_pin_interrupt_configure_dt(&home, stuck ? GPIO_INT_LEVEL_INACTIVE : GPIO_INT_LEVEL_ACTIVE);
	hwinfo_clear_reset_cause();
	sys_poweroff();
}

void power_update(void)
{
	nrf_power_gpregret_set(NRF_POWER, 0, 0x57); /* the start program's word for "be a drive" */
	sys_reboot(SYS_REBOOT_WARM);
}
