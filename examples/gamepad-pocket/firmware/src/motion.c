/* SPDX-License-Identifier: Apache-2.0
 * The LSM6DSO motion sensor, used in SInput mode only. */
#include <zephyr/kernel.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/sys/byteorder.h>
#include "motion.h"

static const struct device *const bus = DEVICE_DT_GET(DT_NODELABEL(i2c0));
#define CHIP 0x6A /* pin SA0 on ground */

/* registers */
#define WHO_AM_I 0x0F
#define CTRL1_XL 0x10
#define CTRL2_G 0x11
#define CTRL3_C 0x12
#define STATUS 0x1E
#define OUTX_L_G 0x22 /* turning x y z, then acceleration x y z, 16 bits each */

/* SInput wants x to the left, y away from the player, z out of the front. Which axis of the chip that is depends on how it
 * lies on the board: { chip's axis, sign }. This is for x to the right and y up; not checked against the board yet. */
static const struct { uint8_t from; int8_t sign; } axis[3] = { { 0, -1 }, { 1, +1 }, { 2, +1 } };

bool motion_start(void)
{
	uint8_t who = 0;

	if (!device_is_ready(bus) || i2c_reg_read_byte(bus, CHIP, WHO_AM_I, &who) || who != 0x6C) {
		return false;
	}
	return !i2c_reg_write_byte(bus, CHIP, CTRL3_C, 0x44) && /* both halves of a number from the same moment */
	       !i2c_reg_write_byte(bus, CHIP, CTRL1_XL, 0x6C) && /* 416 a second, 8 g */
	       !i2c_reg_write_byte(bus, CHIP, CTRL2_G, 0x6C);    /* 416 a second, 2000 degrees a second */
}

void motion_stop(void)
{
	i2c_reg_write_byte(bus, CHIP, CTRL1_XL, 0);
	i2c_reg_write_byte(bus, CHIP, CTRL2_G, 0);
}

static int16_t turned(const uint8_t *from, int a)
{
	int v = (int16_t)sys_get_le16(&from[2 * axis[a].from]) * axis[a].sign;

	return CLAMP(v, INT16_MIN, INT16_MAX);
}

bool motion_read(struct motion *m)
{
	uint8_t status, d[12];

	if (i2c_reg_read_byte(bus, CHIP, STATUS, &status) || !(status & 2) || i2c_burst_read(bus, CHIP, OUTX_L_G, d, sizeof(d))) {
		return false;
	}
	m->us = k_ticks_to_us_floor64(k_uptime_ticks());
	for (int a = 0; a < 3; a++) {
		m->turn[a] = turned(d, a);
		m->accel[a] = turned(d + 6, a);
	}
	return true;
}
