/* SPDX-License-Identifier: Apache-2.0
 * Test gamepad: HID over GATT, 4 buttons from the board's own, a counter in place of the left stick, one output
 * report (rumble). Service layout after Zephyr's peripheral_hids sample (Copyright 2016 Intel Corporation).
 */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>

static struct __packed { uint8_t lx, ly, rx, ry, lt, rt, hat; uint16_t buttons; } now = { .rx = 128, .ry = 128 };
static uint8_t rumble[2];
static atomic_t live;                                                   /* notifications switched on */
static const uint8_t info[] = { 0x11, 0x01, 0x00, 0x03 };
static const uint8_t ref_in[] = { 1, 1 }, ref_out[] = { 2, 2 };
static const uint8_t map[] = {
	0x05, 0x01, 0x09, 0x05, 0xA1, 0x01, 0x85, 0x01,
	0x09, 0x30, 0x09, 0x31, 0x09, 0x32, 0x09, 0x35,                 /* X Y Z Rz */
	0x15, 0x00, 0x26, 0xFF, 0x00, 0x75, 0x08, 0x95, 0x04, 0x81, 0x02,
	0x05, 0x02, 0x09, 0xC5, 0x09, 0xC4, 0x95, 0x02, 0x81, 0x02,     /* Brake, Accelerator */
	0x05, 0x01, 0x09, 0x39, 0x15, 0x01, 0x25, 0x08, 0x35, 0x00, 0x46, 0x3B, 0x01, 0x65, 0x14,
	0x75, 0x08, 0x95, 0x01, 0x81, 0x42, 0x65, 0x00, 0x45, 0x00,     /* hat */
	0x05, 0x09, 0x19, 0x01, 0x29, 0x0F, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x0F, 0x81, 0x02,
	0x95, 0x01, 0x81, 0x03,
	0x85, 0x02, 0x06, 0x00, 0xFF, 0x09, 0x01, 0x15, 0x00, 0x26, 0xFF, 0x00, 0x75, 0x08, 0x95, 0x02, 0x91, 0x02,
	0xC0,
};

#define READ(name, from, size)                                                                                       \
	static ssize_t name(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t n, uint16_t o)        \
	{ return bt_gatt_attr_read(c, a, b, n, o, from, size); }
READ(rd_info, info, sizeof(info))
READ(rd_map, map, sizeof(map))
READ(rd_ref, a->user_data, 2)
READ(rd_in, &now, sizeof(now))
READ(rd_out, rumble, sizeof(rumble))

static ssize_t wr_out(struct bt_conn *c, const struct bt_gatt_attr *a, const void *b, uint16_t n, uint16_t o, uint8_t f)
{
	if (o + n > sizeof(rumble)) {
		return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
	}
	memcpy(rumble + o, b, n);
	printk("PAD %u output report: rumble %u %u\n", k_uptime_get_32(), rumble[0], rumble[1]);
	return n;
}

static ssize_t wr_ctrl(struct bt_conn *c, const struct bt_gatt_attr *a, const void *b, uint16_t n, uint16_t o, uint8_t f)
{
	return n;
}

static void ccc(const struct bt_gatt_attr *a, uint16_t v)
{
	atomic_set(&live, v == BT_GATT_CCC_NOTIFY);
	printk("PAD %u reports %s\n", k_uptime_get_32(), v == BT_GATT_CCC_NOTIFY ? "on" : "off");
}

#define RD BT_GATT_PERM_READ_ENCRYPT
#define WR BT_GATT_PERM_WRITE_ENCRYPT
#define NORSP BT_GATT_CHRC_WRITE_WITHOUT_RESP
BT_GATT_SERVICE_DEFINE(hog,
	BT_GATT_PRIMARY_SERVICE(BT_UUID_HIDS),
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_INFO, BT_GATT_CHRC_READ, RD, rd_info, NULL, NULL),
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT_MAP, BT_GATT_CHRC_READ, RD, rd_map, NULL, NULL),
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY, RD, rd_in, NULL, NULL),
	BT_GATT_CCC(ccc, RD | WR),
	BT_GATT_DESCRIPTOR(BT_UUID_HIDS_REPORT_REF, RD, rd_ref, NULL, (void *)ref_in),
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT, BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE | NORSP, RD | WR, rd_out, wr_out, NULL),
	BT_GATT_DESCRIPTOR(BT_UUID_HIDS_REPORT_REF, RD, rd_ref, NULL, (void *)ref_out),
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_CTRL_POINT, NORSP, WR, NULL, wr_ctrl, NULL),
);

static const struct bt_data ad[] = {
	BT_DATA_BYTES(BT_DATA_FLAGS, BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR),
	BT_DATA_BYTES(BT_DATA_GAP_APPEARANCE, BT_BYTES_LIST_LE16(CONFIG_BT_DEVICE_APPEARANCE)),
	BT_DATA_BYTES(BT_DATA_UUID16_ALL, BT_UUID_16_ENCODE(BT_UUID_HIDS_VAL), BT_UUID_16_ENCODE(BT_UUID_BAS_VAL)),
};
static const struct bt_data sd[] = {
	BT_DATA(BT_DATA_NAME_COMPLETE, CONFIG_BT_DEVICE_NAME, sizeof(CONFIG_BT_DEVICE_NAME) - 1),
};

static void bond(const struct bt_bond_info *b, void *n)
{
	printk("PAD bond with %s\n", bt_addr_le_str(&b->addr));
#if defined(CONFIG_BT_FILTER_ACCEPT_LIST)
	bt_le_filter_accept_list_add(&b->addr);
#endif
	++*(int *)n;
}

static void advertise(struct k_work *w)
{
	uint32_t options = BT_LE_ADV_OPT_CONN;
	int bonds = 0, err;

#if defined(CONFIG_BT_FILTER_ACCEPT_LIST)
	bt_le_filter_accept_list_clear();
#endif
	bt_foreach_bond(BT_ID_DEFAULT, bond, &bonds);
	if (IS_ENABLED(CONFIG_BT_FILTER_ACCEPT_LIST) && bonds) {
		options |= BT_LE_ADV_OPT_FILTER_CONN;
	}
	err = bt_le_adv_start(BT_LE_ADV_PARAM(options, BT_GAP_ADV_FAST_INT_MIN_1, BT_GAP_ADV_FAST_INT_MAX_1, NULL),
			      ad, ARRAY_SIZE(ad), sd, ARRAY_SIZE(sd));
	printk("PAD %u advertising%s, %d bond(s), error %d\n", k_uptime_get_32(),
	       options & BT_LE_ADV_OPT_FILTER_CONN ? " to the accept list" : "", bonds, err);
}
static K_WORK_DEFINE(advertise_work, advertise);

static void again(void)
{
	k_work_submit(&advertise_work);
}
BT_CONN_CB_DEFINE(cb) = { .recycled = again };

#define BUTTON(n) COND_CODE_1(DT_NODE_EXISTS(DT_ALIAS(n)), (GPIO_DT_SPEC_GET(DT_ALIAS(n), gpios),), ())
static const struct gpio_dt_spec sw[] = { BUTTON(sw0) BUTTON(sw1) BUTTON(sw2) BUTTON(sw3) };

int main(void)
{
	uint32_t sent = 0;
	uint16_t last = 0;
	int err;

	for (int i = 0; i < ARRAY_SIZE(sw); i++) {
		gpio_pin_configure_dt(&sw[i], GPIO_INPUT);
	}
	err = bt_enable(NULL);
	if (err) {
		printk("PAD Bluetooth failed to start, error %d\n", err);
		return 0;
	}
	if (IS_ENABLED(CONFIG_SETTINGS)) {
		printk("PAD settings loaded, error %d\n", settings_load());
	}
	advertise(NULL);

	for (;;) {
		uint16_t b = 0;

		k_msleep(IS_ENABLED(CONFIG_PAD_AUTO) ? CONFIG_PAD_PERIOD_MS : 1);
		for (int i = 0; i < ARRAY_SIZE(sw); i++) {
			b |= (gpio_pin_get_dt(&sw[i]) > 0) << i;
		}
		if (!atomic_get(&live) || (!IS_ENABLED(CONFIG_PAD_AUTO) && b == last)) {
			continue;
		}
		now.buttons = b;
		if (bt_gatt_notify_uuid(NULL, BT_UUID_HIDS_REPORT, hog.attrs, &now, sizeof(now))) {
			continue;
		}
		if (b != last) {
			printk("PAD %u buttons %x\n", k_uptime_get_32(), b);
			last = b;
		}
		if (++sent % 50 == 0) {
			printk("PAD %u sent %u reports\n", k_uptime_get_32(), sent);
		}
		if (++now.lx == 0) {
			now.ly++;
		}
	}
}
