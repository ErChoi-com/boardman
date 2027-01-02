/* SPDX-License-Identifier: Apache-2.0
 * The Bluetooth side: a HID over GATT gamepad, standard (pad_report.h) or SInput. */
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/printk.h>
#include <zephyr/settings/settings.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/services/bas.h>
#include <zephyr/bluetooth/uuid.h>
#include <hal/nrf_egu.h>
#include <hal/nrf_radio.h>
#include <nrfx_ppi.h>
#include <string.h>
#include "host/keys.h" /* Zephyr's own, for other_gamepad() */
#include "ble.h"

BUILD_ASSERT(sizeof(CONFIG_BT_DEVICE_NAME) == sizeof(PAD_NAME) && CONFIG_BT_DEVICE_APPEARANCE == PAD_APPEARANCE);

#define SINPUT_NAME PAD_NAME " S"

static bool sinput, running;
static struct bt_conn *host;
static union {
	struct pad_in plain;
	uint8_t sinput[SINPUT_LEN];
} last = { .plain = PAD_IN_REST };
static atomic_t listening, waiting, fresh; /* waiting: for room in the radio part. fresh: the host has just begun to listen */

/* ---- who made it ---- */

static ssize_t rd_maker(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	return bt_gatt_attr_read(c, a, b, l, o, "Boardman", 8);
}

static ssize_t rd_pnp(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	uint16_t v = sinput ? SINPUT_VENDOR_ID : PAD_VENDOR_ID, p = sinput ? SINPUT_PRODUCT_ID : PAD_PRODUCT_ID;
	uint8_t id[7] = { PAD_VENDOR_SOURCE, v & 0xFF, v >> 8, p & 0xFF, p >> 8, PAD_VERSION & 0xFF, PAD_VERSION >> 8 };

	return bt_gatt_attr_read(c, a, b, l, o, id, sizeof(id));
}

BT_GATT_SERVICE_DEFINE(maker,
	BT_GATT_PRIMARY_SERVICE(BT_UUID_DIS),
	BT_GATT_CHARACTERISTIC(BT_UUID_DIS_MANUFACTURER_NAME, BT_GATT_CHRC_READ, BT_GATT_PERM_READ, rd_maker, NULL, NULL),
	BT_GATT_CHARACTERISTIC(BT_UUID_DIS_PNP_ID, BT_GATT_CHRC_READ, BT_GATT_PERM_READ, rd_pnp, NULL, NULL),
);

/* ---- the gamepad ---- */

static const uint8_t hid_info[] = { 0x11, 0x01, 0x00, 0x03 }; /* HID 1.11, no country, can wake a host, stays connectable */
static uint8_t protocol = 1; /* report protocol, the only one */

static ssize_t rd_info(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	return bt_gatt_attr_read(c, a, b, l, o, hid_info, sizeof(hid_info));
}

static ssize_t rd_map(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	return sinput ? bt_gatt_attr_read(c, a, b, l, o, sinput_report_map, sizeof(sinput_report_map))
		      : bt_gatt_attr_read(c, a, b, l, o, pad_report_map, sizeof(pad_report_map));
}

static ssize_t rd_ref(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	return bt_gatt_attr_read(c, a, b, l, o, a->user_data, 2);
}

static ssize_t rd_in(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	return bt_gatt_attr_read(c, a, b, l, o, &last, sinput ? sizeof(last.sinput) : sizeof(last.plain));
}

static ssize_t rd_empty(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	static const uint8_t none[SINPUT_LEN];

	return bt_gatt_attr_read(c, a, b, l, o, none, !sinput ? sizeof(struct pad_rumble) : SINPUT_ASK_LEN);
}

static ssize_t rd_protocol(struct bt_conn *c, const struct bt_gatt_attr *a, void *b, uint16_t l, uint16_t o)
{
	return bt_gatt_attr_read(c, a, b, l, o, &protocol, 1);
}

static ssize_t wr_ignore(struct bt_conn *c, const struct bt_gatt_attr *a, const void *b, uint16_t l, uint16_t o, uint8_t f)
{
	return l; /* "suspend", "wake up" and the protocol: nothing to do here */
}

static ssize_t wr_rumble(struct bt_conn *c, const struct bt_gatt_attr *a, const void *b, uint16_t l, uint16_t o, uint8_t f)
{
	struct pad_rumble r = { 0 };

	if (o != 0 || l > sizeof(r)) {
		return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
	}
	memcpy(&r, b, l);
	rumble_plain(&r);
	return l;
}

static void answer(struct k_work *w);
static K_WORK_DEFINE(answer_work, answer);

/* SInput: byte 0 is the question. Rumble is of two kinds, one as plain strengths, one as frequencies with strengths. */
static ssize_t wr_sinput(struct bt_conn *c, const struct bt_gatt_attr *a, const void *b, uint16_t l, uint16_t o, uint8_t f)
{
	const uint8_t *d = b;

	if (o != 0 || l < 1 || l > SINPUT_ASK_LEN + 1) {
		return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
	}
	if (d[0] == SINPUT_FEATURES) {
		k_work_submit(&answer_work);
	} else if (d[0] == SINPUT_RUMBLE && l >= 6 && d[1] == 2) {
		rumble_from_host(d[2], d[4], 0, 0, 0);
	} else if (d[0] == SINPUT_RUMBLE && l >= 18 && d[1] == 1) {
		rumble_from_host(MAX(d[5], d[9]), MAX(d[13], d[17]), 0, 0, 0); /* the high bytes of 16-bit strengths */
	}
	return l;
}

static void ccc_changed(const struct bt_gatt_attr *a, uint16_t v)
{
	bool on = v & BT_GATT_CCC_NOTIFY; /* a host may set the other bit too */

	atomic_set(&fresh, on);
	atomic_set(&listening, on);
	printk("host %s\n", on ? "listens" : "stopped listening");
}

static void ccc_ignore(const struct bt_gatt_attr *a, uint16_t v)
{
}

#define RD BT_GATT_PERM_READ_ENCRYPT
#define WR BT_GATT_PERM_WRITE_ENCRYPT
#define TO_PAD (BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP)
#define REPORT_IN 8      /* places of values in the lists below */
#define REPORT_ANSWER 12

#define HID_COMMON                                                                                             \
	BT_GATT_PRIMARY_SERVICE(BT_UUID_HIDS),                                                 /* 0 */         \
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_INFO, BT_GATT_CHRC_READ, RD, rd_info, NULL, NULL), /* 1, 2 */      \
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT_MAP, BT_GATT_CHRC_READ, RD, rd_map, NULL, NULL),            \
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_PROTOCOL_MODE, BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE_WITHOUT_RESP, \
			       RD | WR, rd_protocol, wr_ignore, NULL),                         /* 5, 6 */      \
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY, RD, rd_in, NULL, NULL), \
	BT_GATT_CCC(ccc_changed, RD | WR),                                                     /* 9 */         \
	BT_GATT_DESCRIPTOR(BT_UUID_HIDS_REPORT_REF, RD, rd_ref, NULL, (void *)ref_in)          /* 10 */
#define HID_CONTROL BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_CTRL_POINT, BT_GATT_CHRC_WRITE_WITHOUT_RESP, WR, NULL, wr_ignore, NULL)

/* report number, kind: 1 to the host, 2 to the gamepad */
static const uint8_t ref_in[] = { PAD_REPORT_IN, 1 }, ref_rumble[] = { PAD_REPORT_RUMBLE, 2 };
static const uint8_t ref_answer[] = { SINPUT_REPORT_ANSWER, 1 }, ref_ask[] = { SINPUT_REPORT_ASK, 2 };
BUILD_ASSERT(SINPUT_REPORT_IN == PAD_REPORT_IN);

static struct bt_gatt_attr plain_list[] = {
	HID_COMMON,
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT, TO_PAD, RD | WR, rd_empty, wr_rumble, NULL),
	BT_GATT_DESCRIPTOR(BT_UUID_HIDS_REPORT_REF, RD, rd_ref, NULL, (void *)ref_rumble),
	HID_CONTROL,
};
static struct bt_gatt_attr sinput_list[] = {
	HID_COMMON,
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY, RD, rd_empty, NULL, NULL), /* 11, 12 */
	BT_GATT_CCC(ccc_ignore, RD | WR),
	BT_GATT_DESCRIPTOR(BT_UUID_HIDS_REPORT_REF, RD, rd_ref, NULL, (void *)ref_answer),
	BT_GATT_CHARACTERISTIC(BT_UUID_HIDS_REPORT, TO_PAD, RD | WR, rd_empty, wr_sinput, NULL),
	BT_GATT_DESCRIPTOR(BT_UUID_HIDS_REPORT_REF, RD, rd_ref, NULL, (void *)ref_ask),
	HID_CONTROL,
};
static struct bt_gatt_service plain_hid = BT_GATT_SERVICE(plain_list), sinput_hid = BT_GATT_SERVICE(sinput_list);

static void answer(struct k_work *w)
{
	uint8_t to[SINPUT_LEN];
	bt_addr_le_t me[CONFIG_BT_ID_MAX];
	size_t n = ARRAY_SIZE(me);

	bt_id_get(me, &n);
	sinput_features(7500, me[sinput].a.val, to);

	int err = bt_gatt_notify(host, &sinput_list[REPORT_ANSWER], to, sizeof(to));

	printk("asked what it can do%s\n", err ? ", but the answer failed" : "");
}

/* ---- waiting for hosts ----
 * Remembered hosts may always connect. A new one may pair only while the gamepad is "open": before it knows any host,
 * or after HOME + START. Then the old host is sent away, because it would be back first. */

static bool open_wanted, new_host;

static void count(const struct bt_bond_info *i, void *n)
{
	(*(int *)n)++;
}

static int known_hosts(void)
{
	int n = 0;

	bt_foreach_bond(sinput, count, &n);
	return n;
}

bool ble_open(void)
{
	return open_wanted || known_hosts() == 0;
}

static bool on_air; /* hosts can hear it, or will at once */
static bool refused; /* the last try failed */

static void advertise(struct k_work *w)
{
	static const uint8_t open = BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR, closed = BT_LE_AD_NO_BREDR;
	const char *name = sinput ? SINPUT_NAME : PAD_NAME;
	/* all of it fits in the 31 bytes of one advert */
	struct bt_data ad[] = {
		BT_DATA(BT_DATA_FLAGS, ble_open() ? &open : &closed, 1),
		BT_DATA_BYTES(BT_DATA_GAP_APPEARANCE, BT_BYTES_LIST_LE16(PAD_APPEARANCE)),
		BT_DATA_BYTES(BT_DATA_UUID16_ALL, BT_UUID_16_ENCODE(BT_UUID_HIDS_VAL), BT_UUID_16_ENCODE(BT_UUID_BAS_VAL)),
		BT_DATA(BT_DATA_NAME_COMPLETE, name, strlen(name)),
	};
	struct bt_le_adv_param how = *BT_LE_ADV_CONN_FAST_1;

	if (!running || host) {
		return;
	}
	how.id = sinput;
	bt_le_adv_stop(); /* this may call recycled() */

	int err = bt_le_adv_start(&how, ad, ARRAY_SIZE(ad), NULL, 0);

	on_air = !err;
	refused = err;
	printk(err ? "can't advertise, error %d\n" : "waiting for a host\n", err);
}
static K_WORK_DEFINE(advertise_work, advertise);
static K_WORK_DELAYABLE_DEFINE(advertise_later, advertise);

static void close_again(struct k_work *w)
{
	open_wanted = false;
	k_work_submit(&advertise_work);
}
static K_WORK_DELAYABLE_DEFINE(close_work, close_again);

void ble_pair_new(void)
{
	printk("a new host may pair, for 3 minutes\n");
	open_wanted = true;
	k_work_reschedule(&close_work, K_MINUTES(3));
	if (host) {
		bt_conn_disconnect(host, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
	} else {
		k_work_submit(&advertise_work);
	}
}

static enum bt_security_err may_pair(struct bt_conn *c, const struct bt_conn_pairing_feat *const feat)
{
	new_host = ble_open();
	return new_host ? BT_SECURITY_ERR_SUCCESS : BT_SECURITY_ERR_PAIR_NOT_ALLOWED;
}

static void cancel(struct bt_conn *c)
{
}

static void paired(struct bt_conn *c, bool bonded)
{
	printk("paired%s\n", bonded ? " and remembered" : ", not remembered");
	k_work_cancel_delayable(&close_work);
	open_wanted = false;
}

static void not_paired(struct bt_conn *c, enum bt_security_err reason)
{
	printk("pairing failed, reason %d\n", reason);
}

/* ---- the connection ----
 * The radio has a turn every 7.5 ms (or what the host allows). A report handed over just before a turn goes out with it and
 * is as new as can be. So the chip tells us of every packet in the air, which says when the next turns are. */

#define US(us) ((uint32_t)((us) * (uint64_t)CONFIG_SYS_CLOCK_TICKS_PER_SEC / 1000000))
#define BEFORE_MIN US(450)  /* later than this may miss the turn */
#define BEFORE_MAX US(1550) /* one look at the buttons (1 ms) must fall in between */

static uint16_t interval;        /* in 1.25 ms */
static volatile uint32_t turn_at; /* ticks: when the last turn began */

static void packet_in_the_air(const void *unused)
{
	static uint32_t last;
	uint32_t now = k_uptime_ticks();

	nrf_egu_event_clear(NRF_EGU3, NRF_EGU_EVENT_TRIGGERED0);
	if (now - last > US(1500)) {
		turn_at = now; /* the first one after a pause */
	}
	last = now;
}

static void watch_the_air(void)
{
	nrf_ppi_channel_t ch;

	IRQ_CONNECT(SWI3_EGU3_IRQn, 3, packet_in_the_air, NULL, 0);
	nrf_egu_int_enable(NRF_EGU3, NRF_EGU_INT_TRIGGERED0);
	irq_enable(SWI3_EGU3_IRQn);
	nrfx_ppi_channel_alloc(&ch);
	nrfx_ppi_channel_assign(ch, nrf_radio_event_address_get(NRF_RADIO, NRF_RADIO_EVENT_ADDRESS),
				nrf_egu_task_address_get(NRF_EGU3, NRF_EGU_TASK_TRIGGER0));
	nrfx_ppi_channel_enable(ch);
}

static void ask_interval(struct k_work *w)
{
	static const struct bt_le_conn_param fast = BT_LE_CONN_PARAM_INIT(6, 6, 0, 300), easy = BT_LE_CONN_PARAM_INIT(6, 12, 0, 300);
	static bool again;

	if (host && interval > 6) {
		again = !again;
		bt_conn_le_param_update(host, again ? &fast : &easy);
		if (again) {
			k_work_schedule(k_work_delayable_from_work(w), K_SECONDS(5));
		}
	} else {
		again = false;
	}
}
static K_WORK_DELAYABLE_DEFINE(interval_work, ask_interval);

static void stranger(struct k_work *w)
{
	if (host && bt_conn_get_security(host) < BT_SECURITY_L2) {
		bt_conn_disconnect(host, BT_HCI_ERR_REMOTE_USER_TERM_CONN); /* it would only keep others out */
	}
}
static K_WORK_DELAYABLE_DEFINE(stranger_work, stranger);

static void connected(struct bt_conn *c, uint8_t err)
{
	struct bt_conn_info i;

	on_air = false;
	if (err) {
		k_work_submit(&advertise_work);
		return;
	}
	host = bt_conn_ref(c);
	new_host = false;
	atomic_set(&waiting, 0);
	bt_conn_get_info(c, &i);
	interval = i.le.interval;
	printk("connected, a turn every %u us\n", interval * 1250);
	k_work_reschedule(&stranger_work, K_SECONDS(30));
}

static void disconnected(struct bt_conn *c, uint8_t reason)
{
	atomic_set(&listening, 0);
	printk("disconnected, reason 0x%02x\n", reason);
	if (host) {
		bt_conn_unref(host);
		host = NULL;
	}
	rumble_from_host(0, 0, 0, 0, 0);
	atomic_set(&waiting, 0);
}

/* There is room for a connection again. After one has ended that is the moment to be heard again. But stopping to advertise gives its room back
 * too, and starting again for that would go round for ever. */
static void recycled(void)
{
	if (!on_air) {
		k_work_reschedule(&advertise_later, refused ? K_MSEC(200) : K_NO_WAIT); /* a try that fails ends here too */
	}
}

static void security_changed(struct bt_conn *c, bt_security_t level, enum bt_security_err err)
{
	printk(err ? "no encryption, reason %d\n" : "encrypted\n", err);
	if (!err && open_wanted && !new_host) {
		bt_conn_disconnect(c, BT_HCI_ERR_REMOTE_USER_TERM_CONN); /* the old host, but a new one is wanted */
	} else if (!err) {
		k_work_reschedule(&interval_work, K_MSEC(500));
	}
}

static void param_updated(struct bt_conn *c, uint16_t now, uint16_t latency, uint16_t timeout)
{
	interval = now;
	printk("a turn every %u us\n", now * 1250);
}

BT_CONN_CB_DEFINE(conn_cb) = {
	.connected = connected,
	.disconnected = disconnected,
	.recycled = recycled,
	.security_changed = security_changed,
	.le_param_updated = param_updated,
};

/* A phone that changes its address may pair with both gamepads, the standard and the SInput one. Zephyr refuses the second: its list for the radio part
 * can't hold a phone twice. That list isn't in use here (BT_CTLR_PRIVACY=n), so the other gamepad's phones are taken off it. They stay remembered. */
BUILD_ASSERT(!IS_ENABLED(CONFIG_BT_CTLR_PRIVACY));

static void other_gamepad(struct bt_keys *k, void *unused)
{
	if (k->id != sinput) {
		k->state &= ~(BT_KEYS_ID_ADDED | BT_KEYS_ID_PENDING_ADD);
	}
}

int ble_start(bool sinput_mode)
{
	static const struct bt_conn_auth_cb ask = { .pairing_accept = may_pair, .cancel = cancel };
	static struct bt_conn_auth_info_cb tell = { .pairing_complete = paired, .pairing_failed = not_paired };
	bt_addr_le_t me[CONFIG_BT_ID_MAX];
	size_t n = ARRAY_SIZE(me);
	int err;

	sinput = sinput_mode;
	err = bt_gatt_service_register(sinput ? &sinput_hid : &plain_hid);
	err = err ? err : bt_enable(NULL);
	if (err) {
		printk("Bluetooth doesn't start, error %d\n", err);
		return err;
	}
	settings_load_subtree("bt");
	bt_id_get(me, &n);
	if (n < 2) {
		bt_id_create(NULL, NULL); /* the SInput gamepad's own address, kept from now on */
	}
	bt_keys_foreach_type(BT_KEYS_IRK, other_gamepad, NULL);
	bt_conn_auth_cb_register(&ask);
	bt_conn_auth_info_cb_register(&tell);
	bt_set_name(sinput ? SINPUT_NAME : PAD_NAME);
	watch_the_air();
	return 0;
}

void ble_run(bool on)
{
	if (on == running) {
		return;
	}
	running = on;
	if (on) {
		k_work_submit(&advertise_work);
	} else {
		bt_le_adv_stop();
		on_air = false;
		if (host) {
			bt_conn_disconnect(host, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
		}
	}
}

bool ble_listening(void)
{
	return atomic_get(&listening);
}

void ble_battery(uint8_t percent)
{
	if (percent != bt_bas_get_battery_level()) { /* or every host hears it once a second */
		bt_bas_set_battery_level(percent);
	}
}

/* The radio part has room for two reports: one on the air whose arrival isn't confirmed yet, and the next. If it takes ours
 * only later, a turn was lost and reports pile up. Then one turn is left out, so that the next report is a new one again. */
static uint32_t handed_at;
static atomic_t piled_up;

static void taken(struct bt_conn *c, void *user)
{
	if ((uint32_t)k_uptime_ticks() - handed_at > US(1000)) {
		atomic_set(&piled_up, 1);
	}
	atomic_set(&waiting, 0);
}

bool ble_now(void)
{
	uint32_t turn = US(interval * 1250), now = k_uptime_ticks();

	if (!host || !turn || atomic_get(&waiting) || now - handed_at < turn / 2) {
		return false;
	}

	uint32_t left = turn - (now - turn_at) % turn;

	return left >= BEFORE_MIN && left <= BEFORE_MAX && !atomic_cas(&piled_up, 1, 0);
}

bool ble_send(const void *report)
{
	static uint32_t since, sent; /* ms */
	uint32_t now = k_uptime_get_32();
	uint16_t len = sinput ? sizeof(last.sinput) : sizeof(last.plain);
	struct bt_gatt_notify_params p = {
		.attr = &(sinput ? sinput_list : plain_list)[REPORT_IN], .data = &last, .len = len, .func = taken,
	};

	if (!ble_listening()) {
		return false;
	}
	if (atomic_cas(&fresh, 1, 0)) {
		since = now;
		sent = now - 1000;
	}
	/* A fresh listener gets the state at once. A known host counts as listening from the moment that the link is encrypted, but may still be getting
	 * ready and miss it. So it hears it again once a second for ten seconds, or a button held since before the link would stay unseen. */
	if (memcmp(&last, report, len) || (now - since < 10000 && now - sent >= 1000)) {
		memcpy(&last, report, len);
		sent = now;
		atomic_set(&waiting, 1);
		handed_at = k_uptime_ticks();
		if (bt_gatt_notify_cb(host, &p)) { /* without the host's name Zephyr passes over one that set the other bit too */
			atomic_set(&waiting, 0);
			atomic_set(&fresh, 1); /* no room: try again */
			return false;
		}
	}
	return true;
}
