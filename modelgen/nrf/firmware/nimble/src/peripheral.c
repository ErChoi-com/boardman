/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * peripheral: advertises as "NimBLE Counter" and offers one service with one
 * characteristic, a 32-bit counter that goes up once a second. It can be read,
 * and is notified to a peer that subscribes. Pairing is accepted, not needed.
 */
#include <assert.h>
#include <string.h>
#include "host/ble_hs.h"
#include "services/gap/ble_svc_gap.h"
#include "console/console.h"
#include "app.h"

#define NAME "NimBLE Counter"

/* 6e1d0001-5a7b-4c1e-9d2f-3b8a4c5d6e7f (service) and ...0002... (counter) */
#define COUNTER_UUID(n) \
    BLE_UUID128_INIT(0x7f, 0x6e, 0x5d, 0x4c, 0x8a, 0x3b, 0x2f, 0x9d, \
                     0x1e, 0x4c, 0x7b, 0x5a, (n), 0x00, 0x1d, 0x6e)
static const ble_uuid128_t s_svc_uuid = COUNTER_UUID(1);
static const ble_uuid128_t s_chr_uuid = COUNTER_UUID(2);

static uint8_t s_own_addr_type;
static uint16_t s_conn = BLE_HS_CONN_HANDLE_NONE;
static uint16_t s_counter_handle;
static bool s_subscribed;
static uint32_t s_counter;
static struct ble_npl_callout s_second;

static int
counter_access(uint16_t conn, uint16_t handle, struct ble_gatt_access_ctxt *ctxt,
               void *arg)
{
    uint8_t v[4];

    (void)conn;
    (void)handle;
    (void)arg;
    put_le32(v, s_counter);
    return os_mbuf_append(ctxt->om, v, sizeof v) == 0 ? 0
                                                      : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static const struct ble_gatt_svc_def s_services[] = {
    {
        .type = BLE_GATT_SVC_TYPE_PRIMARY,
        .uuid = &s_svc_uuid.u,
        .characteristics = (struct ble_gatt_chr_def[]) {
            {
                .uuid = &s_chr_uuid.u,
                .access_cb = counter_access,
                .val_handle = &s_counter_handle,
                .flags = BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_NOTIFY,
            },
            { 0 },
        },
    },
    { 0 },
};

static void
on_second(struct ble_npl_event *ev)
{
    uint8_t v[4];
    struct os_mbuf *om;
    int rc;

    (void)ev;
    ble_npl_callout_reset(&s_second, ble_npl_time_ms_to_ticks32(1000));
    s_counter++;
    if (s_conn == BLE_HS_CONN_HANDLE_NONE || !s_subscribed) {
        return;
    }
    put_le32(v, s_counter);
    om = ble_hs_mbuf_from_flat(v, sizeof v);
    rc = om != NULL ? ble_gatts_notify_custom(s_conn, s_counter_handle, om)
                    : BLE_HS_ENOMEM;
    if (rc == 0) {
        console_printf("notify counter=%lu\r\n", (unsigned long)s_counter);
    } else {
        console_printf("notify failed rc=%d\r\n", rc);
    }
}

static int on_gap(struct ble_gap_event *ev, void *arg);

static void
advertise(void)
{
    struct ble_hs_adv_fields f = { 0 };
    struct ble_hs_adv_fields rsp = { 0 };
    struct ble_gap_adv_params p = { 0 };
    int rc;

    f.flags = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP;
    f.name = (const uint8_t *)NAME;
    f.name_len = strlen(NAME);
    f.name_is_complete = 1;
    rc = ble_gap_adv_set_fields(&f);
    assert(rc == 0);

    rsp.uuids128 = &s_svc_uuid;
    rsp.num_uuids128 = 1;
    rsp.uuids128_is_complete = 1;
    rc = ble_gap_adv_rsp_set_fields(&rsp);
    assert(rc == 0);

    p.conn_mode = BLE_GAP_CONN_MODE_UND;
    p.disc_mode = BLE_GAP_DISC_MODE_GEN;
    p.itvl_min = BLE_GAP_ADV_ITVL_MS(100);
    p.itvl_max = BLE_GAP_ADV_ITVL_MS(100);
    rc = ble_gap_adv_start(s_own_addr_type, NULL, BLE_HS_FOREVER, &p, on_gap, NULL);
    console_printf(rc == 0 ? "advertising as \"%s\"\r\n"
                           : "advertising as \"%s\" failed\r\n", NAME);
}

static int
on_gap(struct ble_gap_event *ev, void *arg)
{
    (void)arg;

    switch (ev->type) {
    case BLE_GAP_EVENT_CONNECT:
        if (ev->connect.status != 0) {
            console_printf("connection failed status=%d\r\n", ev->connect.status);
            advertise();
            return 0;
        }
        s_conn = ev->connect.conn_handle;
        print_connected(s_conn);
        return 0;

    case BLE_GAP_EVENT_DISCONNECT:
        s_conn = BLE_HS_CONN_HANDLE_NONE;
        s_subscribed = false;
        print_disconnected(ev->disconnect.reason);
        advertise();
        return 0;

    case BLE_GAP_EVENT_MTU:
        console_printf("mtu %u\r\n", ev->mtu.value);
        return 0;

    case BLE_GAP_EVENT_ENC_CHANGE:
        print_encryption(ev->enc_change.conn_handle, ev->enc_change.status);
        return 0;

    case BLE_GAP_EVENT_SUBSCRIBE:
        if (ev->subscribe.attr_handle == s_counter_handle) {
            s_subscribed = ev->subscribe.cur_notify;
            console_printf(s_subscribed ? "subscribed to counter\r\n"
                                        : "unsubscribed from counter\r\n");
        }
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
    int rc;

    rc = ble_svc_gap_device_name_set(NAME);
    assert(rc == 0);
    rc = ble_gatts_count_cfg(s_services);
    assert(rc == 0);
    rc = ble_gatts_add_svcs(s_services);
    assert(rc == 0);

    ble_npl_callout_init(&s_second, nimble_port_get_dflt_eventq(), on_second, NULL);
    ble_npl_callout_reset(&s_second, ble_npl_time_ms_to_ticks32(1000));
}

void
app_ready(uint8_t own_addr_type)
{
    s_own_addr_type = own_addr_type;
    advertise();
}
