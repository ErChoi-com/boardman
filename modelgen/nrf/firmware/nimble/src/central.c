/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * central: looks for a peripheral by name (TARGET_NAME, set by the build),
 * connects, pairs (LE Secure Connections, Just Works, bonded), lists the
 * characteristics, subscribes to every one that notifies, prints what arrives
 * in hex, and writes the peripheral's HID output report once if it has one.
 * After a disconnect it starts over. Built with OPEN it does not pair.
 */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "host/ble_hs.h"
#include "console/console.h"
#include "app.h"

#define UUID_CHARACTERISTIC 0x2803
#define UUID_CCCD           0x2902
#define UUID_HID_REPORT     0x2A4D
#define MAX_CHRS            32

static struct {
    uint16_t handle;        /* of the value */
    uint16_t cccd;
    uint8_t props;
    bool hid_report;
} s_chrs[MAX_CHRS];
static unsigned s_num_chrs;
static unsigned s_next;             /* next to subscribe to */
static uint8_t s_own_addr_type;
static uint16_t s_conn = BLE_HS_CONN_HANDLE_NONE;
static bool s_paired_anew;          /* one second chance per connection */
static struct ble_npl_event s_pair_anew;

static int on_gap(struct ble_gap_event *ev, void *arg);

static void
scan(void)
{
    struct ble_gap_disc_params p = { 0 };
    int rc;

    p.filter_duplicates = 1;        /* active: the name may be in the scan response */
    rc = ble_gap_disc(s_own_addr_type, BLE_HS_FOREVER, &p, on_gap, NULL);
    console_printf(rc == 0 ? "scanning for \"%s\"\r\n"
                           : "scanning for \"%s\" failed\r\n", TARGET_NAME);
}

static void
drop(uint16_t conn, const char *what, int status)
{
    console_printf("%s failed status=%d\r\n", what, status);
    ble_gap_terminate(conn, BLE_ERR_REM_USER_CONN_TERM);
}

/* --- after discovery: subscribe, then write ------------------------------- */

static int
on_written(uint16_t conn, const struct ble_gatt_error *err, struct ble_gatt_attr *attr,
           void *arg)
{
    (void)conn;
    (void)arg;
    console_printf("output report handle=0x%04x write status=%d\r\n",
                   attr != NULL ? attr->handle : 0, err->status);
    return 0;
}

static void
write_output_report(uint16_t conn)
{
    static const uint8_t rumble[] = { 0x80, 0x40 };
    unsigned i;
    int rc;

    for (i = 0; i < s_num_chrs; i++) {
        if (s_chrs[i].hid_report && (s_chrs[i].props & BLE_GATT_CHR_PROP_WRITE)) {
            rc = ble_gattc_write_flat(conn, s_chrs[i].handle, rumble, sizeof rumble,
                                      on_written, NULL);
            if (rc != 0) {
                console_printf("output report write rc=%d\r\n", rc);
            }
            return;
        }
    }
    console_printf("no output report\r\n");
}

static void subscribe_next(uint16_t conn);

static int
on_subscribed(uint16_t conn, const struct ble_gatt_error *err, struct ble_gatt_attr *attr,
              void *arg)
{
    (void)attr;
    (void)arg;
    console_printf("subscribed handle=0x%04x status=%d\r\n",
                   s_chrs[s_next].handle, err->status);
    s_next++;
    subscribe_next(conn);
    return 0;
}

static void
subscribe_next(uint16_t conn)
{
    static const uint8_t notify[] = { 0x01, 0x00 };
    int rc;

    for (; s_next < s_num_chrs; s_next++) {
        if ((s_chrs[s_next].props & BLE_GATT_CHR_PROP_NOTIFY) && s_chrs[s_next].cccd) {
            rc = ble_gattc_write_flat(conn, s_chrs[s_next].cccd, notify, sizeof notify,
                                      on_subscribed, NULL);
            if (rc == 0) {
                return;
            }
            console_printf("subscribe handle=0x%04x rc=%d\r\n", s_chrs[s_next].handle, rc);
        }
    }
    write_output_report(conn);
}

/* --- discovery ------------------------------------------------------------- */

static int
on_descriptor(uint16_t conn, const struct ble_gatt_error *err, uint16_t chr,
              const struct ble_gatt_dsc *dsc, void *arg)
{
    unsigned i;

    (void)chr;
    (void)arg;
    if (err->status == 0) {
        /* A CCCD belongs to the last characteristic before it. */
        if (ble_uuid_u16(&dsc->uuid.u) == UUID_CCCD) {
            for (i = s_num_chrs; i-- > 0;) {
                if (s_chrs[i].handle < dsc->handle) {
                    s_chrs[i].cccd = dsc->handle;
                    break;
                }
            }
        }
        return 0;
    }
    if (err->status != BLE_HS_EDONE) {
        drop(conn, "descriptor discovery", err->status);
        return 0;
    }
    s_next = 0;
    subscribe_next(conn);
    return 0;
}

static int
on_characteristic(uint16_t conn, const struct ble_gatt_error *err,
                  const struct ble_gatt_chr *chr, void *arg)
{
    char uuid[BLE_UUID_STR_LEN];
    int rc;

    (void)arg;
    if (err->status == 0) {
        console_printf("characteristic handle=0x%04x uuid=%s props=0x%02x\r\n",
                       chr->val_handle, ble_uuid_to_str(&chr->uuid.u, uuid),
                       chr->properties);
        if (s_num_chrs < MAX_CHRS) {
            s_chrs[s_num_chrs].handle = chr->val_handle;
            s_chrs[s_num_chrs].cccd = 0;
            s_chrs[s_num_chrs].props = chr->properties;
            s_chrs[s_num_chrs].hid_report = ble_uuid_u16(&chr->uuid.u) == UUID_HID_REPORT;
            s_num_chrs++;
        }
        return 0;
    }
    if (err->status != BLE_HS_EDONE) {
        drop(conn, "characteristic discovery", err->status);
        return 0;
    }
    /* All descriptors of all characteristics in one pass. */
    rc = ble_gattc_disc_all_dscs(conn, 1, 0xFFFF, on_descriptor, NULL);
    if (rc != 0) {
        drop(conn, "descriptor discovery", rc);
    }
    return 0;
}

static void
discover(uint16_t conn)
{
    int rc;

    s_num_chrs = 0;
    rc = ble_gattc_disc_all_chrs(conn, 1, 0xFFFF, on_characteristic, NULL);
    if (rc != 0) {
        drop(conn, "characteristic discovery", rc);
    }
}

/* --- connection ------------------------------------------------------------ */

static void
secure(uint16_t conn)
{
#if APP_OPEN
    discover(conn);
#else
    /* Encrypts with the stored key if there is one, else pairs. */
    int rc = ble_gap_security_initiate(conn);

    if (rc != 0) {
        drop(conn, "pairing", rc);
    }
#endif
}

/* Runs after the failed attempt is cleared away: NimBLE can't start another
 * from within the event that reports it. */
static void
on_pair_anew(struct ble_npl_event *ev)
{
    (void)ev;
    if (s_conn != BLE_HS_CONN_HANDLE_NONE) {
        secure(s_conn);
    }
}

static int
on_mtu(uint16_t conn, const struct ble_gatt_error *err, uint16_t mtu, void *arg)
{
    (void)arg;
    if (err->status == BLE_HS_ENOTCONN) {
        return 0;
    }
    if (err->status == 0) {
        console_printf("mtu %u\r\n", mtu);
    } else {
        console_printf("mtu exchange status=%d\r\n", err->status);
    }
    secure(conn);
    return 0;
}

static void
on_report(const struct ble_gap_disc_desc *disc)
{
    struct ble_gap_conn_params p = {
        .scan_itvl = BLE_GAP_SCAN_ITVL_MS(60),
        .scan_window = BLE_GAP_SCAN_WIN_MS(60),
        .itvl_min = BLE_GAP_CONN_ITVL_MS(30),
        .itvl_max = BLE_GAP_CONN_ITVL_MS(30),
        .latency = 0,
        .supervision_timeout = BLE_GAP_SUPERVISION_TIMEOUT_MS(4000),
    };
    struct ble_hs_adv_fields f;
    int rc;

    if (ble_hs_adv_parse_fields(&f, disc->data, disc->length_data) != 0 ||
        f.name == NULL || f.name_len != strlen(TARGET_NAME) ||
        memcmp(f.name, TARGET_NAME, f.name_len) != 0) {
        return;
    }
    console_printf("found %s rssi=%d\r\n", addr_str(&disc->addr), disc->rssi);
    ble_gap_disc_cancel();
    rc = ble_gap_connect(s_own_addr_type, &disc->addr, 10000, &p, on_gap, NULL);
    if (rc != 0) {
        console_printf("connect rc=%d\r\n", rc);
        scan();
    }
}

static void
on_notification(const struct ble_gap_event *ev)
{
    static const char hex[] = "0123456789abcdef";
    uint8_t data[32];
    char text[3 * sizeof data + 1];
    uint16_t len = OS_MBUF_PKTLEN(ev->notify_rx.om);
    uint16_t shown = len < sizeof data ? len : sizeof data;
    unsigned i;

    os_mbuf_copydata(ev->notify_rx.om, 0, shown, data);
    for (i = 0; i < shown; i++) {
        text[3 * i] = ' ';
        text[3 * i + 1] = hex[data[i] >> 4];
        text[3 * i + 2] = hex[data[i] & 15];
    }
    text[3 * shown] = '\0';
    console_printf("notification handle=0x%04x len=%u data=%s%s\r\n",
                   ev->notify_rx.attr_handle, len, text + (shown > 0), shown < len ? " ..." : "");
}

static int
on_gap(struct ble_gap_event *ev, void *arg)
{
    struct ble_gap_conn_desc d;
    uint16_t conn;
    int rc;

    (void)arg;
    switch (ev->type) {
    case BLE_GAP_EVENT_DISC:
        on_report(&ev->disc);
        return 0;

    case BLE_GAP_EVENT_CONNECT:
        if (ev->connect.status != 0) {
            console_printf("connection failed status=%d\r\n", ev->connect.status);
            scan();
            return 0;
        }
        conn = s_conn = ev->connect.conn_handle;
        s_paired_anew = false;
        print_connected(conn);
        rc = ble_gattc_exchange_mtu(conn, on_mtu, NULL);
        if (rc != 0) {
            drop(conn, "mtu exchange", rc);
        }
        return 0;

    case BLE_GAP_EVENT_DISCONNECT:
        s_conn = BLE_HS_CONN_HANDLE_NONE;
        print_disconnected(ev->disconnect.reason);
        scan();
        return 0;

    case BLE_GAP_EVENT_ENC_CHANGE:
        conn = ev->enc_change.conn_handle;
        print_encryption(conn, ev->enc_change.status);
        if (ev->enc_change.status == 0) {
            discover(conn);
        } else if (ev->enc_change.status == BLE_HS_HCI_ERR(BLE_ERR_PINKEY_MISSING) &&
                   !s_paired_anew && ble_gap_conn_find(conn, &d) == 0) {
            /* The peripheral no longer has our key: forget it and pair again. */
            s_paired_anew = true;
            ble_store_util_delete_peer(&d.peer_id_addr);
            ble_npl_eventq_put(nimble_port_get_dflt_eventq(), &s_pair_anew);
        } else {
            ble_gap_terminate(conn, BLE_ERR_REM_USER_CONN_TERM);
        }
        return 0;

    case BLE_GAP_EVENT_REPEAT_PAIRING:
        if (ble_gap_conn_find(ev->repeat_pairing.conn_handle, &d) == 0) {
            ble_store_util_delete_peer(&d.peer_id_addr);
        }
        return BLE_GAP_REPEAT_PAIRING_RETRY;

    case BLE_GAP_EVENT_NOTIFY_RX:
        on_notification(ev);
        return 0;

#if APP_FAST
    case BLE_GAP_EVENT_PHY_UPDATE_COMPLETE:
        console_printf("phy tx=%uM rx=%uM status=%d\r\n", ev->phy_updated.tx_phy,
                       ev->phy_updated.rx_phy, ev->phy_updated.status);
        return 0;
#endif

    default:
        return 0;
    }
}

void
app_init(void)
{
    ble_npl_event_init(&s_pair_anew, on_pair_anew, NULL);
}

void
app_ready(uint8_t own_addr_type)
{
    s_own_addr_type = own_addr_type;
    scan();
}
