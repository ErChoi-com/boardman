/* SPDX-License-Identifier: Apache-2.0
 * Test host for the gamepad: finds it by name, connects, pairs (Secure Connections, Just Works), reads its HID service,
 * prints every report and writes an output report. Closes the link CENTRAL_ROUNDS times to try the stored bond.
 */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/printk.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>

#define SAY(fmt, ...) printk("HOST %u " fmt "\n", k_uptime_get_32(), ##__VA_ARGS__)
#define WAIT K_SECONDS(40)                                              /* an ATT or pairing step ends before this */

static K_SEM_DEFINE(step, 0, 1);                                        /* the step main() waits for has ended */
static K_SEM_DEFINE(gone, 0, 1);                                        /* no link any more */
static struct bt_conn *link;
static int result;
static uint32_t reports, lost;
static uint16_t expect;
static uint16_t svc_end, h_map, h_in, h_out, h_ccc, h_ref[2];
static int refs;

static void done(int err)
{
	result = err;
	k_sem_give(&step);
}

static int wait_step(void)
{
	return k_sem_take(&step, WAIT) ? -ETIMEDOUT : result;
}

static bool is_ours(struct bt_data *d, void *found)
{
	if (d->type == BT_DATA_NAME_COMPLETE && d->data_len == sizeof(CONFIG_CENTRAL_PEER_NAME) - 1 &&
	    !memcmp(d->data, CONFIG_CENTRAL_PEER_NAME, d->data_len)) {
		*(bool *)found = true;
	}
	return true;
}

static void seen(const bt_addr_le_t *addr, int8_t rssi, uint8_t type, struct net_buf_simple *ad)
{
	struct bt_conn *c = NULL;
	bool found = false;
	int err;

	bt_data_parse(ad, is_ours, &found);
	if (!found || bt_le_scan_stop()) {
		return;
	}
	SAY("found \"%s\" at %s, %d dBm", CONFIG_CENTRAL_PEER_NAME, bt_addr_le_str(addr), rssi);
	err = bt_conn_le_create(addr, BT_CONN_LE_CREATE_CONN,
				BT_LE_CONN_PARAM(CONFIG_CENTRAL_INTERVAL, CONFIG_CENTRAL_INTERVAL, 0, 400), &c);
	if (err) {
		done(err);
	} else {
		bt_conn_unref(c);                                       /* connected() takes its own */
	}
}

static void connected(struct bt_conn *conn, uint8_t err)
{
	if (!err) {
		link = bt_conn_ref(conn);
	}
	done(err);
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
	done(-ENOTCONN);                                                /* ends a step that was under way */
}

static void recycled(void)
{
	k_sem_give(&gone);
}

static void secured(struct bt_conn *conn, bt_security_t level, enum bt_security_err err)
{
	done(err);
}
BT_CONN_CB_DEFINE(cb) = {
	.connected = connected, .disconnected = disconnected, .recycled = recycled, .security_changed = secured,
};

static uint8_t attribute(struct bt_conn *conn, const struct bt_gatt_attr *a, struct bt_gatt_discover_params *p)
{
	if (!a) {
		done(0);
		return BT_GATT_ITER_STOP;
	}
	if (p->type == BT_GATT_DISCOVER_PRIMARY) {
		p->start_handle = a->handle;
		svc_end = ((struct bt_gatt_service_val *)a->user_data)->end_handle;
		done(0);
		return BT_GATT_ITER_STOP;
	}
	if (p->type == BT_GATT_DISCOVER_CHARACTERISTIC) {
		const struct bt_gatt_chrc *c = a->user_data;

		if (!bt_uuid_cmp(c->uuid, BT_UUID_HIDS_REPORT_MAP)) {
			h_map = c->value_handle;
		} else if (!bt_uuid_cmp(c->uuid, BT_UUID_HIDS_REPORT)) {
			*(c->properties & BT_GATT_CHRC_NOTIFY ? &h_in : &h_out) = c->value_handle;
		}
	} else if (!bt_uuid_cmp(a->uuid, BT_UUID_GATT_CCC)) {
		h_ccc = a->handle;
	} else if (!bt_uuid_cmp(a->uuid, BT_UUID_HIDS_REPORT_REF) && refs < ARRAY_SIZE(h_ref)) {
		h_ref[refs++] = a->handle;
	}
	return BT_GATT_ITER_CONTINUE;
}

static int discover(struct bt_gatt_discover_params *p, uint8_t type, const struct bt_uuid *uuid)
{
	int err;

	p->func = attribute;
	p->type = type;
	p->uuid = uuid;
	p->end_handle = svc_end;
	err = bt_gatt_discover(link, p);
	return err ? err : wait_step();
}

static uint8_t buf[200];
static uint16_t got;

static uint8_t on_read(struct bt_conn *conn, uint8_t err, struct bt_gatt_read_params *p, const void *data, uint16_t n)
{
	if (err || !data) {
		done(err);
		return BT_GATT_ITER_STOP;
	}
	n = MIN(n, sizeof(buf) - got);
	memcpy(buf + got, data, n);
	got += n;
	return BT_GATT_ITER_CONTINUE;
}

static int read_value(uint16_t handle)
{
	static struct bt_gatt_read_params p;
	int err;

	p = (struct bt_gatt_read_params){ .func = on_read, .handle_count = 1, .single.handle = handle };
	got = 0;
	err = bt_gatt_read(link, &p);
	return err ? err : wait_step();
}

static void on_write(struct bt_conn *conn, uint8_t err, struct bt_gatt_write_params *p)
{
	done(err);
}

static void on_subscribe(struct bt_conn *conn, uint8_t err, struct bt_gatt_subscribe_params *p)
{
	done(err);
}

static uint8_t on_report(struct bt_conn *conn, struct bt_gatt_subscribe_params *p, const void *data, uint16_t n)
{
	const uint8_t *d = data;
	uint16_t count;

	if (!d) {
		return BT_GATT_ITER_STOP;
	}
	if (n < 9) {
		SAY("report of %u bytes, 9 expected", n);
		return BT_GATT_ITER_CONTINUE;
	}
	count = sys_get_le16(d);
	if (reports && count != expect) {
		lost += (uint16_t)(count - expect);
	}
	expect = count + 1;
	reports++;
	SAY("report %u: count %u buttons %04x right %u %u triggers %u %u hat %u, lost %u",
	    reports, count, sys_get_le16(d + 7), d[2], d[3], d[4], d[5], d[6], lost);
	return BT_GATT_ITER_CONTINUE;
}

static int use_pad(void)
{
	static struct bt_gatt_discover_params find;
	static struct bt_gatt_subscribe_params sub;
	static struct bt_gatt_write_params wr;
	static uint8_t rumble[2] = { 40, 80 };
	bool known;
	int err;

	known = bt_le_bond_exists(BT_ID_DEFAULT, bt_conn_get_dst(link));
	err = bt_conn_set_security(link, BT_SECURITY_L2);
	if (!err) {
		err = wait_step();
	}
	if (err) {
		SAY("no encryption, error %d", err);
		return err;
	}
	SAY("encrypted with %s", known ? "the stored bond" : "a new pairing");

	h_map = h_in = h_out = h_ccc = refs = 0;
	svc_end = BT_ATT_LAST_ATTRIBUTE_HANDLE;
	find = (struct bt_gatt_discover_params){ .start_handle = BT_ATT_FIRST_ATTRIBUTE_HANDLE };
	err = discover(&find, BT_GATT_DISCOVER_PRIMARY, BT_UUID_HIDS);
	if (!err && svc_end == BT_ATT_LAST_ATTRIBUTE_HANDLE) {
		err = -ENOENT;
	}
	if (!err) {
		uint16_t first = find.start_handle;

		err = discover(&find, BT_GATT_DISCOVER_CHARACTERISTIC, NULL);
		find.start_handle = first;
	}
	if (!err) {
		err = discover(&find, BT_GATT_DISCOVER_DESCRIPTOR, NULL);
	}
	if (err || !h_map || !h_in || !h_out || !h_ccc) {
		SAY("HID service not complete, error %d", err);
		return err ? err : -ENOENT;
	}
	SAY("HID service: map %u, input %u (ccc %u), output %u", h_map, h_in, h_ccc, h_out);

	for (int i = 0; i < refs; i++) {
		err = read_value(h_ref[i]);
		if (err) {
			return err;
		}
		SAY("report reference: id %u type %u", buf[0], buf[1]);
	}
	err = read_value(h_map);
	SAY("report map: %u bytes, first %02x %02x, last %02x, error %d", got, buf[0], buf[1], buf[got ? got - 1 : 0], err);
	if (err) {
		return err;
	}

	reports = lost = 0;
	sub = (struct bt_gatt_subscribe_params){ .notify = on_report, .subscribe = on_subscribe, .value_handle = h_in,
						 .ccc_handle = h_ccc, .value = BT_GATT_CCC_NOTIFY };
	atomic_set_bit(sub.flags, BT_GATT_SUBSCRIBE_FLAG_VOLATILE);
	err = bt_gatt_subscribe(link, &sub);
	err = err ? err : wait_step();
	SAY("subscribed, error %d", err);
	if (err) {
		return err;
	}

	wr = (struct bt_gatt_write_params){ .func = on_write, .handle = h_out, .data = rumble, .length = sizeof(rumble) };
	err = bt_gatt_write(link, &wr);
	err = err ? err : wait_step();
	SAY("output report %u %u written, error %d", rumble[0], rumble[1], err);
	rumble[0]++;
	return err;
}

static void bond(const struct bt_bond_info *b, void *n)
{
	SAY("bond with %s", bt_addr_le_str(&b->addr));
#if defined(CONFIG_BT_FILTER_ACCEPT_LIST)
	bt_le_filter_accept_list_add(&b->addr);
#endif
	++*(int *)n;
}

static int find_pad(void)
{
	int bonds = 0;

#if defined(CONFIG_BT_FILTER_ACCEPT_LIST)
	bt_le_filter_accept_list_clear();
#endif
	bt_foreach_bond(BT_ID_DEFAULT, bond, &bonds);
#if defined(CONFIG_BT_FILTER_ACCEPT_LIST)
	if (bonds) {
		SAY("connecting through the accept list");
		return bt_conn_le_create_auto(BT_CONN_LE_CREATE_CONN_AUTO,
					      BT_LE_CONN_PARAM(CONFIG_CENTRAL_INTERVAL, CONFIG_CENTRAL_INTERVAL, 0, 400));
	}
#endif
	SAY("scanning for \"%s\"", CONFIG_CENTRAL_PEER_NAME);
	return bt_le_scan_start(BT_LE_SCAN_ACTIVE, seen);
}

int main(void)
{
	int err, rounds = 0;

	err = bt_enable(NULL);
	if (err) {
		SAY("Bluetooth failed to start, error %d", err);
		return 0;
	}
	if (IS_ENABLED(CONFIG_SETTINGS)) {
		SAY("settings loaded, error %d", settings_load());
	}

	for (;;) {
		k_sem_reset(&step);
		k_sem_reset(&gone);
		err = find_pad();
		if (err) {
			SAY("cannot look for the pad, error %d", err);
			return 0;
		}
		k_sem_take(&step, K_FOREVER);
		if (!link) {
			SAY("no connection, error %d", result);
			k_msleep(100);
			continue;
		}
		if (use_pad()) {
			bt_conn_disconnect(link, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
		} else if (rounds < CONFIG_CENTRAL_ROUNDS) {
			while (reports < CONFIG_CENTRAL_REPORTS && k_sem_take(&step, K_MSEC(20))) {
			}
			rounds++;
			SAY("closing connection %d after %u reports, %u lost", rounds, reports, lost);
			bt_conn_disconnect(link, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
		}
		bt_conn_drop(&link);
		k_sem_take(&gone, K_FOREVER);
	}
}
