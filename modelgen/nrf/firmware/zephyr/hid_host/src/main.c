/* SPDX-License-Identifier: Apache-2.0
 * The other end of a Bluetooth gamepad, keyboard or mouse: does what a computer does with a HID-over-GATT device, and tells it on
 * the serial port. Looks for a device that offers the HID service, connects, pairs (Secure Connections where the device can,
 * Just Works), reads the report map, the battery and the device's IDs, and turns every input report on.
 *
 * Each line is "<microseconds since the start> <WORD> <values>". Lines it takes: "out <id> <hex>", "feature <id> <hex>", "disconnect",
 * "forget" (drops the pairing and the link), "off" (no link, no search) and "on".
 */
#include <stdlib.h>
#include <string.h>
#include <zephyr/device.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>

#define WAIT K_SECONDS(31)                                              /* an ATT or pairing step has ended by then */
#define INTERVAL 24                                                     /* 30 ms, where computers start; the device may ask for less */
#define MAX_REPORTS 16

struct report {
	uint16_t handle, ref, ccc;
	uint8_t id, type, properties;                                   /* type 1 input, 2 output, 3 feature */
	struct bt_gatt_subscribe_params sub;
};

static K_MUTEX_DEFINE(saying);
static K_SEM_DEFINE(step, 0, 1);                                        /* the step main() waits for has ended */
static K_SEM_DEFINE(gone, 0, 1);                                        /* no link any more */
static K_SEM_DEFINE(wake, 0, 1);                                        /* a line came in, or the link went */
static struct bt_conn *link;
static int result;
static bool wanted = true;
static struct report reports[MAX_REPORTS];
static int n_reports;
static uint16_t svc_end, h_map, h_battery, h_pnp, h_name;
static struct bt_gatt_subscribe_params battery_sub;
static char name[32];

#define SAY(fmt, ...) do { \
	k_mutex_lock(&saying, K_FOREVER); \
	printk("%llu " fmt "\n", k_ticks_to_us_floor64(k_uptime_ticks()), ##__VA_ARGS__); \
	k_mutex_unlock(&saying); \
} while (0)

static void say_hex(const char *head, const uint8_t *d, size_t n)
{
	k_mutex_lock(&saying, K_FOREVER);
	printk("%llu %s ", k_ticks_to_us_floor64(k_uptime_ticks()), head);
	for (size_t i = 0; i < n; i++) {
		printk("%02x", d[i]);
	}
	printk("\n");
	k_mutex_unlock(&saying);
}

static void done(int err)
{
	result = err;
	k_sem_give(&step);
}

static int wait_step(int started)
{
	if (started) {
		return started;
	}
	return k_sem_take(&step, WAIT) ? -ETIMEDOUT : result;
}

/* ------------------------------------------------------------------ looking for a device */
struct seen {
	bool hid;
	char name[sizeof(name)];
};

static bool field(struct bt_data *d, void *user)
{
	struct seen *s = user;

	if (d->type == BT_DATA_UUID16_ALL || d->type == BT_DATA_UUID16_SOME) {
		for (int i = 0; i + 1 < d->data_len; i += 2) {
			s->hid |= sys_get_le16(d->data + i) == BT_UUID_HIDS_VAL;
		}
	} else if (d->type == BT_DATA_NAME_COMPLETE || d->type == BT_DATA_NAME_SHORTENED) {
		size_t n = MIN(d->data_len, sizeof(s->name) - 1);

		memcpy(s->name, d->data, n);
		s->name[n] = 0;
	}
	return true;
}

static void heard(const struct bt_le_scan_recv_info *info, struct net_buf_simple *ad)
{
	static bt_addr_le_t offers;                                     /* whose advertisement offered HID; its name comes in the scan response */
	static bool offered;
	struct seen s = { 0 };
	bool known = bt_le_bond_exists(BT_ID_DEFAULT, info->addr);
	struct bt_conn *c = NULL;
	int err;

	bt_data_parse(ad, field, &s);
	if (s.name[0]) {
		strcpy(name, s.name);
	}
	if (info->adv_type == BT_GAP_ADV_TYPE_SCAN_RSP) {
		s.hid |= offered && bt_addr_le_eq(&offers, info->addr);
	} else if (!(info->adv_props & BT_GAP_ADV_PROP_CONNECTABLE)) {
		return;
	} else if (s.hid && !known && !s.name[0] && (info->adv_props & BT_GAP_ADV_PROP_SCANNABLE) &&
		   !(offered && bt_addr_le_eq(&offers, info->addr))) {
		offered = true;
		bt_addr_le_copy(&offers, info->addr);
		return;
	}
	if (!(s.hid || known) || bt_le_scan_stop()) {
		return;
	}
	offered = false;
	SAY("FOUND %s %d %s", bt_addr_le_str(info->addr), info->rssi, name);
	err = bt_conn_le_create(info->addr, BT_CONN_LE_CREATE_CONN, BT_LE_CONN_PARAM(INTERVAL, INTERVAL, 0, 400), &c);
	if (err) {
		done(err);
	} else {
		bt_conn_unref(c);                                       /* connected() takes its own */
	}
}
static struct bt_le_scan_cb scan_cb = { .recv = heard };

/* ------------------------------------------------------------------ the link */
static void connected(struct bt_conn *conn, uint8_t err)
{
	struct bt_conn_info info;

	if (err) {
		SAY("NOT_CONNECTED %u", err);
	} else {
		link = bt_conn_ref(conn);
		bt_conn_get_info(conn, &info);
		SAY("CONNECTED %u %u %u", info.le.interval_us, info.le.latency, info.le.timeout * 10);
	}
	done(err);
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
	SAY("DISCONNECTED %u", reason);
	done(-ENOTCONN);                                                /* ends a step that was under way */
	k_sem_give(&wake);
}

static void recycled(void)
{
	k_sem_give(&gone);
}

static void secured(struct bt_conn *conn, bt_security_t level, enum bt_security_err err)
{
	if (err) {
		SAY("NOT_ENCRYPTED %u", err);
	} else {
		SAY("ENCRYPTED %u %u", level, bt_conn_enc_key_size(conn));
	}
	done(err);
}

static void params(struct bt_conn *conn, uint16_t interval, uint16_t latency, uint16_t timeout)
{
	SAY("INTERVAL %u %u %u", interval * 1250, latency, timeout * 10);
}

static void phy(struct bt_conn *conn, struct bt_conn_le_phy_info *p)
{
	SAY("PHY %u %u", p->tx_phy, p->rx_phy);
}
BT_CONN_CB_DEFINE(cb) = {
	.connected = connected, .disconnected = disconnected, .recycled = recycled, .security_changed = secured, .le_param_updated = params, .le_phy_updated = phy,
};

static void paired(struct bt_conn *conn, bool bonded)
{
	SAY("PAIRED %s", bonded ? "bonded" : "not_bonded");
}

static void pairing_failed(struct bt_conn *conn, enum bt_security_err reason)
{
	SAY("PAIRING_FAILED %u", reason);
}
static struct bt_conn_auth_info_cb auth_info = { .pairing_complete = paired, .pairing_failed = pairing_failed };

/* ------------------------------------------------------------------ what the device has */
static uint8_t attribute(struct bt_conn *conn, const struct bt_gatt_attr *a, struct bt_gatt_discover_params *p)
{
	struct report *last = n_reports ? &reports[n_reports - 1] : NULL;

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
		} else if (!bt_uuid_cmp(c->uuid, BT_UUID_BAS_BATTERY_LEVEL)) {
			h_battery = c->value_handle;
		} else if (!bt_uuid_cmp(c->uuid, BT_UUID_DIS_PNP_ID)) {
			h_pnp = c->value_handle;
		} else if (!bt_uuid_cmp(c->uuid, BT_UUID_GAP_DEVICE_NAME)) {
			h_name = c->value_handle;
		} else if (!bt_uuid_cmp(c->uuid, BT_UUID_HIDS_REPORT) && n_reports < MAX_REPORTS) {
			reports[n_reports++] = (struct report){ .handle = c->value_handle, .properties = c->properties };
		}
	} else if (!bt_uuid_cmp(a->uuid, BT_UUID_GATT_CCC) || !bt_uuid_cmp(a->uuid, BT_UUID_HIDS_REPORT_REF)) {
		for (int i = 0; i < n_reports && reports[i].handle < a->handle; i++) {
			last = &reports[i];
		}
		if (last) {
			*(bt_uuid_cmp(a->uuid, BT_UUID_GATT_CCC) ? &last->ref : &last->ccc) = a->handle;
		}
	}
	return BT_GATT_ITER_CONTINUE;
}

static struct bt_gatt_discover_params find;

static int discover(uint8_t type, const struct bt_uuid *uuid, uint16_t from, uint16_t to)
{
	find = (struct bt_gatt_discover_params){ .func = attribute, .type = type, .uuid = uuid, .start_handle = from, .end_handle = to };
	return wait_step(bt_gatt_discover(link, &find));
}

static uint8_t buf[512];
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

	p = (struct bt_gatt_read_params){ .func = on_read, .handle_count = 1, .single.handle = handle };
	got = 0;
	return wait_step(bt_gatt_read(link, &p));
}

static void on_subscribe(struct bt_conn *conn, uint8_t err, struct bt_gatt_subscribe_params *p)
{
	done(err);
}

static uint8_t on_report(struct bt_conn *conn, struct bt_gatt_subscribe_params *p, const void *data, uint16_t n)
{
	struct report *r = CONTAINER_OF(p, struct report, sub);
	char head[12];

	if (!data) {
		return BT_GATT_ITER_STOP;
	}
	snprintk(head, sizeof(head), "IN %u", r->id);
	say_hex(head, data, n);
	return BT_GATT_ITER_CONTINUE;
}

static uint8_t on_battery(struct bt_conn *conn, struct bt_gatt_subscribe_params *p, const void *data, uint16_t n)
{
	if (data && n) {
		SAY("BATTERY %u", *(const uint8_t *)data);
	}
	return data ? BT_GATT_ITER_CONTINUE : BT_GATT_ITER_STOP;
}

static int subscribe(struct bt_gatt_subscribe_params *p, bt_gatt_notify_func_t heard_it, uint16_t handle, uint16_t ccc)
{
	*p = (struct bt_gatt_subscribe_params){ .notify = heard_it, .subscribe = on_subscribe, .value_handle = handle, .ccc_handle = ccc, .value = BT_GATT_CCC_NOTIFY };
	atomic_set_bit(p->flags, BT_GATT_SUBSCRIBE_FLAG_VOLATILE);
	return wait_step(bt_gatt_subscribe(link, p));
}

static void on_mtu(struct bt_conn *conn, uint8_t err, struct bt_gatt_exchange_params *p)
{
	done(0);
}

static int use_device(void)
{
	static struct bt_gatt_exchange_params mtu;
	uint16_t first;
	int err;

	err = wait_step(bt_conn_set_security(link, BT_SECURITY_L2));
	if (err) {
		return err;
	}
	mtu.func = on_mtu;
	err = wait_step(bt_gatt_exchange_mtu(link, &mtu));
	if (err) {
		return err;
	}

	n_reports = h_map = h_battery = h_pnp = h_name = 0;
	svc_end = 0;
	err = discover(BT_GATT_DISCOVER_PRIMARY, BT_UUID_HIDS, BT_ATT_FIRST_ATTRIBUTE_HANDLE, BT_ATT_LAST_ATTRIBUTE_HANDLE);
	if (!err && !svc_end) {
		SAY("NO_HID_SERVICE");
		return -ENOENT;
	}
	first = find.start_handle;
	err = err ? err : discover(BT_GATT_DISCOVER_CHARACTERISTIC, NULL, BT_ATT_FIRST_ATTRIBUTE_HANDLE, BT_ATT_LAST_ATTRIBUTE_HANDLE);
	err = err ? err : discover(BT_GATT_DISCOVER_DESCRIPTOR, NULL, first, svc_end);
	if (err) {
		SAY("FAILED reading_the_services %d", err);
		return err;
	}
	if (h_name && !read_value(h_name)) {
		SAY("NAME %.*s", got, buf);
	}
	if (h_pnp && !read_value(h_pnp) && got == 7) {
		SAY("IDS %u %04x %04x %04x", buf[0], sys_get_le16(buf + 1), sys_get_le16(buf + 3), sys_get_le16(buf + 5));
	}
	err = h_map ? read_value(h_map) : -ENOENT;
	if (err) {
		SAY("FAILED reading_the_report_map %d", err);
		return err;
	}
	say_hex("MAP", buf, got);

	for (int i = 0; i < n_reports; i++) {
		struct report *r = &reports[i];

		if (r->ref && !read_value(r->ref) && got == 2) {
			r->id = buf[0];
			r->type = buf[1];
		}
		SAY("REPORT %u %u", r->id, r->type);
	}
	for (int i = 0; i < n_reports; i++) {
		struct report *r = &reports[i];

		if (r->type == 1 && r->ccc) {
			err = subscribe(&r->sub, on_report, r->handle, r->ccc);
			if (err) {
				SAY("FAILED turning_on_report_%u %d", r->id, err);
				return err;
			}
		}
	}
	if (h_battery && !read_value(h_battery) && got) {
		SAY("BATTERY %u", buf[0]);
		subscribe(&battery_sub, on_battery, h_battery, h_battery + 1);   /* its CCC comes right after it, if it has one */
	}
	SAY("READY");
	return 0;
}

/* ------------------------------------------------------------------ lines from outside */
K_MSGQ_DEFINE(lines, 160, 8, 4);
static const struct device *const console = DEVICE_DT_GET(DT_CHOSEN(zephyr_console));

static void typed(const struct device *dev, void *user)
{
	static char line[160];
	static size_t n;
	uint8_t c;

	for (uart_irq_update(dev); uart_irq_rx_ready(dev) > 0; uart_irq_update(dev)) {
		while (uart_fifo_read(dev, &c, 1) == 1) {
			if (c != '\n' && c != '\r') {
				line[n < sizeof(line) - 1 ? n++ : n] = c;
				continue;
			}
			line[n] = 0;
			if (n) {
				k_msgq_put(&lines, line, K_NO_WAIT);
				k_sem_give(&wake);
			}
			n = 0;
		}
	}
}

static void on_write(struct bt_conn *conn, uint8_t err, struct bt_gatt_write_params *p)
{
	done(err);
}

static void send(const char *line, uint8_t type)
{
	static struct bt_gatt_write_params wr;
	static uint8_t data[64];
	char *rest;
	int id = strtol(line, &rest, 0), err = -ENOENT;
	size_t n;

	while (*rest == ' ') {
		rest++;
	}
	n = hex2bin(rest, strlen(rest), data, sizeof(data));
	for (int i = 0; i < n_reports && link; i++) {
		struct report *r = &reports[i];

		if (r->id == id && r->type == type) {
			if (r->properties & BT_GATT_CHRC_WRITE_WITHOUT_RESP && type == 2) {
				err = bt_gatt_write_without_response(link, r->handle, data, n, false);
			} else {
				wr = (struct bt_gatt_write_params){ .func = on_write, .handle = r->handle, .data = data, .length = n };
				k_sem_reset(&step);
				err = wait_step(bt_gatt_write(link, &wr));
			}
			break;
		}
	}
	SAY("%s %d %d", type == 2 ? "OUT" : "FEATURE", id, err);
}

/* true: the link has to go */
static bool take(const char *line)
{
	if (!strncmp(line, "out ", 4)) {
		send(line + 4, 2);
	} else if (!strncmp(line, "feature ", 8)) {
		send(line + 8, 3);
	} else if (!strcmp(line, "on")) {
		wanted = true;
	} else if (!strcmp(line, "off")) {
		wanted = false;
		return true;
	} else if (!strcmp(line, "disconnect")) {
		return true;
	} else if (!strcmp(line, "forget")) {
		SAY("FORGOTTEN %d", bt_unpair(BT_ID_DEFAULT, NULL));    /* ends the link too */
	} else {
		SAY("UNKNOWN %s", line);
	}
	return false;
}

static bool up(void)
{
	struct bt_conn_info info;

	return link && !bt_conn_get_info(link, &info) && info.state == BT_CONN_STATE_CONNECTED;
}

int main(void)
{
	char line[160];
	int err;

	uart_irq_callback_set(console, typed);
	uart_irq_rx_enable(console);
	err = bt_enable(NULL);
	if (err) {
		SAY("FAILED starting_bluetooth %d", err);
		return 0;
	}
	bt_le_scan_cb_register(&scan_cb);
	bt_conn_auth_info_cb_register(&auth_info);

	for (;;) {
		while (!wanted) {
			k_sem_take(&wake, K_FOREVER);
			while (!k_msgq_get(&lines, line, K_NO_WAIT)) {
				take(line);
			}
		}
		k_sem_reset(&step);
		k_sem_reset(&gone);
		name[0] = 0;
		SAY("LOOKING");
		err = bt_le_scan_start(BT_LE_SCAN_PARAM(BT_LE_SCAN_TYPE_ACTIVE, BT_LE_SCAN_OPT_NONE, BT_GAP_SCAN_FAST_INTERVAL, BT_GAP_SCAN_FAST_WINDOW), NULL);
		if (err) {
			SAY("FAILED looking %d", err);
			return 0;
		}
		while (k_sem_take(&step, K_MSEC(50))) {
			if (!k_msgq_get(&lines, line, K_NO_WAIT) && take(line) && !bt_le_scan_stop()) {
				break;
			}
		}
		if (!link) {
			k_msleep(10);
			continue;
		}
		if (use_device() && up()) {
			bt_conn_disconnect(link, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
		}
		while (up()) {
			k_sem_take(&wake, K_FOREVER);
			while (!k_msgq_get(&lines, line, K_NO_WAIT)) {
				if (take(line) && up()) {
					bt_conn_disconnect(link, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
				}
			}
		}
		bt_conn_drop(&link);
		k_sem_take(&gone, K_FOREVER);
	}
}
