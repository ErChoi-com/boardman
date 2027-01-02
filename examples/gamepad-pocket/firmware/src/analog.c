/* SPDX-License-Identifier: Apache-2.0
 * The chip's voltmeter. Zephyr's own driver can't average several inputs in one go, the maker's can. */
#include <zephyr/kernel.h>
#include <zephyr/devicetree.h>
#include <nrfx_saadc.h>
#include "analog.h"

#define SAADC DT_NODELABEL(adc)
#define AIN(i) (NRF_SAADC_INPUT_AIN0 + DT_PROP_BY_IDX(DT_PATH(zephyr_user), analog_inputs, i))

static K_SEM_DEFINE(ready, 0, 1);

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
	static const uint8_t from[] = { AIN(0), AIN(1), AIN(2), AIN(3), AIN(4), AIN(5), AIN(6) };
	nrfx_saadc_channel_t ch[IN_COUNT + 1];

	IRQ_CONNECT(DT_IRQN(SAADC), DT_IRQ(SAADC, priority), nrfx_isr, nrfx_saadc_irq_handler, 0);
	nrfx_saadc_init(DT_IRQ(SAADC, priority));
	for (int i = 0; i <= IN_COUNT; i++) {
		ch[i] = (nrfx_saadc_channel_t)NRFX_SAADC_DEFAULT_CHANNEL_SE(from[i], i);
		ch[i].channel_config.reference = NRF_SAADC_REFERENCE_INTERNAL; /* 0.6 V */
		if (i == IN_BATTERY) {
			/* up to 2.4 V, which is 4.8 V before the two 1M resistors */
			ch[i].channel_config.gain = NRF_SAADC_GAIN1_4;
			ch[i].channel_config.acq_time = NRF_SAADC_ACQTIME_40US;
		} else {
			ch[i].channel_config.gain = NRF_SAADC_GAIN1_3; /* up to 1.8 V, the sensors' supply */
			ch[i].channel_config.acq_time = NRF_SAADC_ACQTIME_3US;
		}
	}
	nrfx_saadc_channels_config(ch, ARRAY_SIZE(ch));
}

/* Eight readings of each input, averaged by the chip. */
static void read(uint32_t inputs, int16_t *to, int count)
{
	nrfx_saadc_simple_mode_set(inputs, NRF_SAADC_RESOLUTION_14BIT, NRF_SAADC_OVERSAMPLE_8X, done);
	nrfx_saadc_buffer_set(to, count);
	nrfx_saadc_mode_trigger();
	k_sem_take(&ready, K_MSEC(5));
}

void analog_read(uint16_t v[IN_COUNT])
{
	static int16_t raw[IN_COUNT];

	read(BIT_MASK(IN_COUNT), raw, IN_COUNT);
	for (int i = 0; i < IN_COUNT; i++) {
		v[i] = MAX(raw[i], 0); /* a little below 0 V reads as less than nothing */
	}
}

/* Once a second at most: every reading takes a little charge out of C5, which the resistors need 50 ms to bring back. */
uint32_t analog_battery_mv(void)
{
	static int16_t raw;

	read(BIT(IN_BATTERY), &raw, 1);
	return MAX(raw, 0) * 2u * 2400 / 16384;
}
