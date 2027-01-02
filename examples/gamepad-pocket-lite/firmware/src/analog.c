/* SPDX-License-Identifier: Apache-2.0
 * The chip's voltmeter, and the switch chip (74HC4051) in front of it. Zephyr's own driver can't average in one go, the maker's can. */
#include <zephyr/kernel.h>
#include <zephyr/devicetree.h>
#include <zephyr/drivers/gpio.h>
#include <nrfx_saadc.h>
#include "analog.h"

#define PINS DT_PATH(zephyr_user)
#define SAADC DT_NODELABEL(adc)
#define AIN(i) (NRF_SAADC_INPUT_AIN0 + DT_PROP_BY_IDX(PINS, analog_inputs, i))
#define SETTLE_US 5 /* the switch chip takes 0.1 us; the pairs' 10 k and the line's 50 pF want 3 us for 14 bits */

enum { MUX, BATTERY }; /* as in analog_inputs */

static K_SEM_DEFINE(ready, 0, 1);
static const struct gpio_dt_spec to[] = {
	GPIO_DT_SPEC_GET_BY_IDX(PINS, mux_gpios, 0), GPIO_DT_SPEC_GET_BY_IDX(PINS, mux_gpios, 1), GPIO_DT_SPEC_GET_BY_IDX(PINS, mux_gpios, 2),
};
static const uint8_t input[] = DT_PROP(PINS, mux_inputs);
BUILD_ASSERT(ARRAY_SIZE(input) == IN_COUNT);

static void done(const nrfx_saadc_evt_t *e)
{
	if (e->type == NRFX_SAADC_EVT_READY) {
		nrf_saadc_task_trigger(NRF_SAADC, NRF_SAADC_TASK_SAMPLE);
	} else if (e->type == NRFX_SAADC_EVT_DONE) {
		k_sem_give(&ready);
	}
}

void analog_start(void)
{
	nrfx_saadc_channel_t ch[] = { NRFX_SAADC_DEFAULT_CHANNEL_SE(AIN(0), MUX), NRFX_SAADC_DEFAULT_CHANNEL_SE(AIN(1), BATTERY) };

	for (int i = 0; i < ARRAY_SIZE(to); i++) {
		gpio_pin_configure_dt(&to[i], GPIO_OUTPUT_INACTIVE);
	}
	IRQ_CONNECT(DT_IRQN(SAADC), DT_IRQ(SAADC, priority), nrfx_isr, nrfx_saadc_irq_handler, 0);
	nrfx_saadc_init(DT_IRQ(SAADC, priority));
	ch[MUX].channel_config.reference = ch[BATTERY].channel_config.reference = NRF_SAADC_REFERENCE_INTERNAL; /* 0.6 V */
	ch[MUX].channel_config.gain = NRF_SAADC_GAIN1_6;         /* up to 3.6 V */
	ch[MUX].channel_config.acq_time = NRF_SAADC_ACQTIME_3US; /* enough for 10 k */
	ch[BATTERY].channel_config.gain = NRF_SAADC_GAIN1_4;     /* up to 2.4 V, which is 4.8 V before the two 1M resistors */
	ch[BATTERY].channel_config.acq_time = NRF_SAADC_ACQTIME_40US;
	nrfx_saadc_channels_config(ch, ARRAY_SIZE(ch));
}

/* Eight readings, averaged by the chip. A little below 0 V reads as less than nothing. */
static uint16_t read(int channel)
{
	static int16_t raw;

	nrfx_saadc_simple_mode_set(BIT(channel), NRF_SAADC_RESOLUTION_14BIT, NRF_SAADC_OVERSAMPLE_8X, done);
	nrfx_saadc_buffer_set(&raw, 1);
	nrfx_saadc_mode_trigger();
	k_sem_take(&ready, K_MSEC(5));
	return MAX(raw, 0);
}

void analog_read(uint16_t v[IN_COUNT])
{
	for (int i = 0; i < IN_COUNT; i++) {
		for (int line = 0; line < ARRAY_SIZE(to); line++) {
			gpio_pin_set_dt(&to[line], input[i] >> line & 1);
		}
		k_busy_wait(SETTLE_US);
		v[i] = read(MUX);
	}
}

/* Once a second at most: every reading takes a little charge out of C5, which the resistors need 50 ms to bring back. */
uint32_t analog_battery_mv(void)
{
	return read(BATTERY) * 2u * 2400 / 16384;
}

void analog_stop(void)
{
	for (int i = 0; i < ARRAY_SIZE(to); i++) {
		gpio_pin_set_dt(&to[i], 0);
	}
}
