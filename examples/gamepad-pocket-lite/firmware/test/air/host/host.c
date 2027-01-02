/* SPDX-License-Identifier: Apache-2.0
 * A computer or phone with Bluetooth, acting out a text file:
 *   on, off        may connect to a gamepad it knows; off: ends the link, as its settings page would
 *   new, known     may also pair with one it doesn't know (the list of new devices is open); only with known ones
 *   gone, back     it is carried out of reach, and back again. air.py does that, by letting the air swallow everything
 *   forget         deletes every gamepad it knew
 *   rumble S W TIME REPEATS     strong and weak 0 to 100, in 10 ms
 *   deaf, listen   stops taking reports, and takes them again
 *   slow, fast     wants a turn every 50 ms, every 7.5 ms */
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/settings/settings.h>
#include "script.h"
#include "bsim_args_runner.h"

static bool on, pairing, scanning, sinput;
static struct bt_conn *pad;
static uint16_t to_pad;
static struct bt_gatt_subscribe_params reports;
static struct bt_gatt_discover_params look;
static void go_on(struct k_work *w);
static K_WORK_DELAYABLE_DEFINE(go_on_work, go_on);

static void known(const struct bt_bond_info *i, void *to)
{
	const bt_addr_le_t **who = to;

	*who = *who && bt_addr_le_eq(*who, &i->addr) ? NULL : *who;
}

static bool knows(const bt_addr_le_t *a)
{
	const bt_addr_le_t *who = a;

	bt_foreach_bond(BT_ID_DEFAULT, known, &who);
	return !who;
}

static bool is_pad(struct bt_data *d, void *yes)
{
	if (d->type == BT_DATA_NAME_COMPLETE && d->data_len >= 12 && !memcmp(d->data, "Boardman Pad", 12)) {
		*(bool *)yes = true;
	}
	return true;
}

static void heard(const bt_addr_le_t *a, int8_t rssi, uint8_t type, struct net_buf_simple *ad)
{
	bool yes = false;

	if (!on || pad || type != BT_GAP_ADV_TYPE_ADV_IND) {
		return;
	}
	bt_data_parse(ad, is_pad, &yes);
	if (!yes || (!knows(a) && !pairing)) {
		return;
	}
	bt_le_scan_stop();
	scanning = false;

	int err = bt_conn_le_create(a, BT_CONN_LE_CREATE_CONN, BT_LE_CONN_PARAM(24, 40, 0, 72), &pad); /* as Linux does */

	if (err) {
		pad = NULL;
		k_work_reschedule(&go_on_work, K_MSEC(300));
	}
}

static void go_on(struct k_work *w)
{
	if (on && !pad && !scanning) {
		scanning = !bt_le_scan_start(BT_LE_SCAN_PASSIVE, heard);
		if (!scanning) {
			k_work_reschedule(&go_on_work, K_MSEC(300));
		}
	}
}

static void explore(struct k_work *w);
static K_WORK_DEFINE(explore_work, explore);

static uint8_t report(struct bt_conn *c, struct bt_gatt_subscribe_params *p, const void *data, uint16_t len)
{
	const uint8_t *d = data;

	if (data) {
		printk("in ");
		for (int i = 0; i < MIN(len, 20); i++) {
			printk("%02x", d[i]);
		}
		printk("\n");
	}
	return BT_GATT_ITER_CONTINUE;
}

static void subscribed(struct bt_conn *c, uint8_t err, struct bt_gatt_subscribe_params *p)
{
	printk(err ? "can't listen, %d\n" : p->value ? "listening, %s\n" : "deaf\n", err ? (void *)(intptr_t)err : sinput ? "sinput" : "plain");
}

static uint8_t found(struct bt_conn *c, const struct bt_gatt_attr *a, struct bt_gatt_discover_params *p)
{
	static uint16_t in;

	if (!a) {
		if (in && to_pad) {
			reports = (struct bt_gatt_subscribe_params){ .notify = report, .subscribe = subscribed, .value = BT_GATT_CCC_NOTIFY,
								     .value_handle = in, .ccc_handle = in + 1 };
			reports.value |= get_device_nbr() == 2 ? BT_GATT_CCC_INDICATE : 0; /* some hosts set both bits */
			atomic_set_bit(reports.flags, BT_GATT_SUBSCRIBE_FLAG_VOLATILE);

			int err = bt_gatt_subscribe(c, &reports);

			if (err) {
				printk("can't ask for reports, %d\n", err);
			}
		} else {
			printk("no gamepad in it\n");
		}
		in = 0;
		return BT_GATT_ITER_STOP;
	}

	const struct bt_gatt_chrc *ch = a->user_data;

	if (!in) {
		in = ch->value_handle, to_pad = 0, sinput = false;
	} else if (ch->properties & BT_GATT_CHRC_NOTIFY) {
		sinput = true;
	} else {
		to_pad = ch->value_handle;
	}
	return BT_GATT_ITER_CONTINUE;
}

static void bigger(struct bt_conn *c, uint8_t err, struct bt_gatt_exchange_params *p)
{
	k_work_submit(&explore_work);
}

static void explore(struct k_work *w)
{
	static const struct bt_uuid_16 report = BT_UUID_INIT_16(BT_UUID_HIDS_REPORT_VAL);

	look = (struct bt_gatt_discover_params){ .uuid = &report.uuid, .func = found, .start_handle = 1, .end_handle = 0xFFFF,
						 .type = BT_GATT_DISCOVER_CHARACTERISTIC };
	if (pad && bt_gatt_discover(pad, &look)) {
		printk("can't look into it\n");
	}
}

static void connected(struct bt_conn *c, uint8_t err)
{
	char a[BT_ADDR_LE_STR_LEN];

	if (err) {
		bt_conn_unref(c);
		pad = NULL;
		k_work_reschedule(&go_on_work, K_MSEC(100));
		return;
	}
	bt_addr_le_to_str(bt_conn_get_dst(c), a, sizeof(a));
	printk("link up, %s %s\n", knows(bt_conn_get_dst(c)) ? "known" : "unknown", a);
	to_pad = 0;
	err = bt_conn_set_security(c, BT_SECURITY_L2);
	if (err) {
		printk("no security, %d\n", err);
	}
}

static void disconnected(struct bt_conn *c, uint8_t reason)
{
	printk("link down, reason 0x%02x\n", reason);
	if (pad) {
		bt_conn_unref(pad);
		pad = NULL;
	}
}

static void recycled(void)
{
	k_work_reschedule(&go_on_work, K_MSEC(100));
}

static void security(struct bt_conn *c, bt_security_t level, enum bt_security_err err)
{
	printk(err ? "not encrypted, reason %d\n" : "encrypted\n", err);
	if (err) {
		bt_conn_disconnect(c, BT_HCI_ERR_AUTH_FAIL);
	} else {
		static struct bt_gatt_exchange_params ask = { .func = bigger };

		if (bt_gatt_exchange_mtu(c, &ask)) {
			k_work_submit(&explore_work); /* they have agreed on it already */
		}
	}
}

static bool params(struct bt_conn *c, struct bt_le_conn_param *p)
{
	return true;
}

BT_CONN_CB_DEFINE(cb) = {
	.connected = connected, .disconnected = disconnected, .recycled = recycled, .security_changed = security, .le_param_req = params,
};

static void paired(struct bt_conn *c, bool bonded) { printk("paired%s\n", bonded ? "" : ", not kept"); }
static void not_paired(struct bt_conn *c, enum bt_security_err reason) { printk("pairing failed, reason %d\n", reason); }

static void start(void)
{
	bt_addr_le_t me = { .type = BT_ADDR_LE_RANDOM, .a.val = { get_device_nbr(), 2, 3, 4, 5, 0xC6 } }; /* the same after each start */

	bt_id_create(&me, NULL);

	int err = bt_enable(NULL);

	settings_load();
	if (err) {
		printk("no Bluetooth, %d\n", err);
	}
	k_work_reschedule(&go_on_work, K_NO_WAIT);
}

static void act(char *w[])
{
	if (!strcmp(w[0], "on")) {
		on = true;
		k_work_reschedule(&go_on_work, K_NO_WAIT);
	} else if (!strcmp(w[0], "off")) {
		on = false;
		if (scanning) {
			bt_le_scan_stop();
			scanning = false;
		}
		if (pad) {
			bt_conn_disconnect(pad, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
		}
	} else if (!strcmp(w[0], "new") || !strcmp(w[0], "known")) {
		pairing = w[0][0] == 'n';
	} else if (!strcmp(w[0], "gone") || !strcmp(w[0], "back")) {
		/* the air does this: see air.py */
	} else if (!strcmp(w[0], "forget")) {
		bt_unpair(BT_ID_DEFAULT, NULL);
	} else if (!strcmp(w[0], "rumble")) {
		uint8_t plain[8] = { 3, 0, 0, atoi(w[1]), atoi(w[2]), atoi(w[3]), 0, atoi(w[4]) };
		uint8_t other[48] = { 1, 2, atoi(w[1]) * 2, 0, atoi(w[2]) * 2, 0 };

		if (pad && to_pad && reports.value && !bt_gatt_write_without_response(pad, to_pad, sinput ? other : plain, sinput ? 48 : 8, false)) {
			printk("rumbles %s %s %s %s\n", w[1], w[2], w[3], w[4]);
		}
	} else if (!strcmp(w[0], "deaf") || !strcmp(w[0], "listen")) {
		if (pad && to_pad) {
			w[0][0] == 'd' ? bt_gatt_unsubscribe(pad, &reports) : bt_gatt_subscribe(pad, &reports);
		}
	} else if (!strcmp(w[0], "slow") || !strcmp(w[0], "fast")) {
		if (pad) {
			bt_conn_le_param_update(pad, w[0][0] == 's' ? BT_LE_CONN_PARAM(40, 40, 0, 400) : BT_LE_CONN_PARAM(6, 6, 0, 400));
		}
	} else {
		bs_trace_error_line("what is %s?\n", w[0]);
	}
}

int main(void)
{
	static struct bt_conn_auth_info_cb tell = { .pairing_complete = paired, .pairing_failed = not_paired };
	uint32_t ms;
	char *w[10];

	start();
	bt_conn_auth_info_cb_register(&tell);
	while (script_line(&ms, w)) {
		k_sleep(K_TIMEOUT_ABS_MS(ms));
		act(w);
	}
	return 0;
}
