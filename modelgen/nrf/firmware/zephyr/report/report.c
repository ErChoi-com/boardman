/* SPDX-License-Identifier: Apache-2.0
 * Linked beside an unmodified Zephyr program: prints each link event in a plain line that starts with "LINK <ms>".
 */
#include <zephyr/kernel.h>
#include <zephyr/init.h>
#include <zephyr/sys/printk.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/hci.h>

#define SAY(fmt, ...) printk("LINK %u " fmt "\n", k_uptime_get_32(), ##__VA_ARGS__)

static void connected(struct bt_conn *conn, uint8_t err)
{
	struct bt_conn_info i;

	if (err) {
		SAY("connect failed, reason 0x%02x %s", err, bt_hci_err_to_str(err));
		return;
	}
	if (bt_conn_get_info(conn, &i)) {
		return;
	}
	SAY("connected as %s, interval %u us, latency %u, timeout %u ms",
	    i.role == BT_CONN_ROLE_CENTRAL ? "central" : "peripheral",
	    i.le.interval_us, i.le.latency, i.le.timeout * 10U);
	SAY("  peer %s, its address on the air %s", bt_addr_le_str(i.le.dst), bt_addr_le_str(i.le.remote));
	SAY("  self %s, our address on the air %s", bt_addr_le_str(i.le.src), bt_addr_le_str(i.le.local));
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
	SAY("disconnected, reason 0x%02x %s", reason, bt_hci_err_to_str(reason));
}

static void params(struct bt_conn *conn, uint16_t interval, uint16_t latency, uint16_t timeout)
{
	SAY("parameters now interval %u us, latency %u, timeout %u ms", interval * 1250U, latency, timeout * 10U);
}

#if defined(CONFIG_BT_SMP)
static void identity(struct bt_conn *conn, const bt_addr_le_t *rpa, const bt_addr_le_t *id)
{
	SAY("private address %s belongs to %s", bt_addr_le_str(rpa), bt_addr_le_str(id));
}

static void security(struct bt_conn *conn, bt_security_t level, enum bt_security_err err)
{
	struct bt_conn_info i;

	if (err) {
		SAY("security failed, level %u, error %d", level, err);
	} else if (!bt_conn_get_info(conn, &i)) {
		SAY("security now level %u, key %u bytes, secure connections %s", level,
		    i.security.enc_key_size, i.security.flags & BT_SECURITY_FLAG_SC ? "yes" : "no");
	}
}

static void paired(struct bt_conn *conn, bool bonded)
{
	SAY("paired, %s", bonded ? "bonded" : "not bonded");
}

static void pairing_failed(struct bt_conn *conn, enum bt_security_err err)
{
	SAY("pairing failed, error %d", err);
}

static struct bt_conn_auth_info_cb info = { .pairing_complete = paired, .pairing_failed = pairing_failed };

static int start(void)
{
	return bt_conn_auth_info_cb_register(&info);
}
SYS_INIT(start, APPLICATION, 0);
#endif

#if defined(CONFIG_BT_USER_PHY_UPDATE)
static const char *phy(uint8_t p)
{
	return p == BT_GAP_LE_PHY_1M ? "1M" : p == BT_GAP_LE_PHY_2M ? "2M" : p == BT_GAP_LE_PHY_CODED ? "coded" : "?";
}

static void phy_updated(struct bt_conn *conn, struct bt_conn_le_phy_info *p)
{
	SAY("phy now send %s, receive %s", phy(p->tx_phy), phy(p->rx_phy));
}
#endif

#if defined(CONFIG_BT_USER_DATA_LEN_UPDATE)
static void data_len(struct bt_conn *conn, struct bt_conn_le_data_len_info *d)
{
	SAY("data length now send %u bytes %u us, receive %u bytes %u us",
	    d->tx_max_len, d->tx_max_time, d->rx_max_len, d->rx_max_time);
}
#endif

BT_CONN_CB_DEFINE(ble_report) = {
	.connected = connected,
	.disconnected = disconnected,
	.le_param_updated = params,
#if defined(CONFIG_BT_SMP)
	.identity_resolved = identity,
	.security_changed = security,
#endif
#if defined(CONFIG_BT_USER_PHY_UPDATE)
	.le_phy_updated = phy_updated,
#endif
#if defined(CONFIG_BT_USER_DATA_LEN_UPDATE)
	.le_data_len_updated = data_len,
#endif
};
