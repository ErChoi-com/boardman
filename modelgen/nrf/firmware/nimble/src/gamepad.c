/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * gamepad: a game controller over Bluetooth LE (HID over GATT), "NimBLE Gamepad".
 *
 * One stick, one hat switch, 12 buttons, and a two-byte rumble report from the
 * host. The four buttons of the nRF52840 DK drive it, active low with pull-ups:
 *     P0.11  button 1
 *     P0.12  button 2
 *     P0.24  button 3, and the hat points up
 *     P0.25  button 4, and the stick goes fully right
 * (the last two so that every field of the report can be seen to move).
 *
 * The HID reports need an encrypted link: the host pairs when it first touches
 * them (LE Secure Connections, Just Works) and the bond is kept in flash. Hold
 * button 1 alone during reset to forget all bonds.
 */
#include <assert.h>
#include <string.h>
#include "nrf.h"
#include "host/ble_hs.h"
#include "services/gap/ble_svc_gap.h"
#include "services/bas/ble_svc_bas.h"
#include "console/console.h"
#include "app.h"

#define NAME                "NimBLE Gamepad"
#define APPEARANCE_GAMEPAD  0x03C4

#define REPORT_ID_INPUT     1
#define REPORT_ID_RUMBLE    2
#define REPORT_TYPE_INPUT   1
#define REPORT_TYPE_OUTPUT  2

/* --- the report map: what the host learns about the reports --------------- */

static const uint8_t s_report_map[] = {
    0x05, 0x01,             /* Usage Page (Generic Desktop) */
    0x09, 0x05,             /* Usage (Gamepad) */
    0xA1, 0x01,             /* Collection (Application) */

    0x85, REPORT_ID_INPUT,  /*   Report ID */
    0x09, 0x01,             /*   Usage (Pointer) */
    0xA1, 0x00,             /*   Collection (Physical) */
    0x09, 0x30,             /*     Usage (X) */
    0x09, 0x31,             /*     Usage (Y) */
    0x15, 0x81,             /*     Logical Minimum (-127) */
    0x25, 0x7F,             /*     Logical Maximum (127) */
    0x75, 0x08,             /*     Report Size (8) */
    0x95, 0x02,             /*     Report Count (2) */
    0x81, 0x02,             /*     Input (Data, Variable, Absolute) */
    0xC0,                   /*   End Collection */
    0x05, 0x09,             /*   Usage Page (Button) */
    0x19, 0x01,             /*   Usage Minimum (1) */
    0x29, 0x0C,             /*   Usage Maximum (12) */
    0x15, 0x00,             /*   Logical Minimum (0) */
    0x25, 0x01,             /*   Logical Maximum (1) */
    0x75, 0x01,             /*   Report Size (1) */
    0x95, 0x0C,             /*   Report Count (12) */
    0x81, 0x02,             /*   Input (Data, Variable, Absolute) */
    0x05, 0x01,             /*   Usage Page (Generic Desktop) */
    0x09, 0x39,             /*   Usage (Hat switch) */
    0x15, 0x00,             /*   Logical Minimum (0: up, clockwise in 45 degrees) */
    0x25, 0x07,             /*   Logical Maximum (7) */
    0x35, 0x00,             /*   Physical Minimum (0) */
    0x46, 0x3B, 0x01,       /*   Physical Maximum (315) */
    0x65, 0x14,             /*   Unit (degrees) */
    0x75, 0x04,             /*   Report Size (4) */
    0x95, 0x01,             /*   Report Count (1) */
    0x81, 0x42,             /*   Input (Data, Variable, Absolute, Null State) */
    0x65, 0x00,             /*   Unit (None) */
    0x45, 0x00,             /*   Physical Maximum (0) */

    0x85, REPORT_ID_RUMBLE, /*   Report ID */
    0x06, 0x00, 0xFF,       /*   Usage Page (Vendor 0xFF00) */
    0x09, 0x01,             /*   Usage (1) */
    0x15, 0x00,             /*   Logical Minimum (0) */
    0x26, 0xFF, 0x00,       /*   Logical Maximum (255) */
    0x75, 0x08,             /*   Report Size (8) */
    0x95, 0x02,             /*   Report Count (2) */
    0x91, 0x02,             /*   Output (Data, Variable, Absolute) */
    0xC0,                   /* End Collection */
};

/* The input report as sent; the report ID is not part of it over GATT. */
#define HAT_UP      0
#define HAT_CENTRE  8       /* outside 0..7: "null state" */
struct __attribute__((packed)) input_report {
    int8_t x;               /* -127 left .. 127 right */
    int8_t y;               /* -127 up .. 127 down */
    uint16_t buttons_hat;   /* bits 0..11 buttons 1..12, bits 12..15 hat */
};
_Static_assert(sizeof(struct input_report) == 4, "input report");

static struct input_report s_input = { 0, 0, HAT_CENTRE << 12 };
static uint8_t s_rumble[2];     /* strong, weak: 0..255 */

static const uint8_t s_hid_info[] = {
    0x11, 0x01,             /* HID 1.11 */
    0x00,                   /* no country */
    0x02,                   /* normally connectable, does not wake the host */
};
static uint8_t s_protocol_mode = 1;     /* report protocol */

/* The USB-IF vendor 0x1209 is pid.codes, whose products 0x0001..0x000F are for
 * private tests. Put your own numbers here before giving a device to anyone. */
static const uint8_t s_pnp_id[] = {
    0x02,                   /* the vendor number is one of the USB-IF's */
    0x09, 0x12,             /* vendor 0x1209 */
    0x01, 0x00,             /* product 0x0001 */
    0x00, 0x01,             /* version 1.0.0 */
};

static uint8_t s_own_addr_type;
static uint16_t s_conn = BLE_HS_CONN_HANDLE_NONE;
static uint16_t s_input_handle;
static bool s_subscribed;
static bool s_encrypted;

/* --- GATT ----------------------------------------------------------------- */

enum what {
    HID_INFO, REPORT_MAP, PROTOCOL_MODE, CONTROL_POINT, INPUT, RUMBLE,
    INPUT_REF, RUMBLE_REF, MANUFACTURER, MODEL, PNP_ID
};

static int
reply(struct ble_gatt_access_ctxt *ctxt, const void *data, size_t len)
{
    return os_mbuf_append(ctxt->om, data, len) == 0 ? 0
                                                    : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static int
on_access(uint16_t conn, uint16_t handle, struct ble_gatt_access_ctxt *ctxt, void *arg)
{
    static const uint8_t input_ref[] = { REPORT_ID_INPUT, REPORT_TYPE_INPUT };
    static const uint8_t rumble_ref[] = { REPORT_ID_RUMBLE, REPORT_TYPE_OUTPUT };
    bool write = ctxt->op == BLE_GATT_ACCESS_OP_WRITE_CHR;
    uint8_t in[2];
    uint16_t len = 0;

    (void)conn;
    (void)handle;
    if (write && ble_hs_mbuf_to_flat(ctxt->om, in, sizeof in, &len) != 0) {
        return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    }

    switch ((enum what)(uintptr_t)arg) {
    case HID_INFO:
        return reply(ctxt, s_hid_info, sizeof s_hid_info);
    case REPORT_MAP:
        return reply(ctxt, s_report_map, sizeof s_report_map);
    case PROTOCOL_MODE:
        if (!write) {
            return reply(ctxt, &s_protocol_mode, 1);
        }
        if (len == 1 && in[0] <= 1) {
            s_protocol_mode = in[0];
        }
        return 0;
    case CONTROL_POINT:
        if (len == 1) {
            console_printf("host %s\r\n", in[0] == 0 ? "suspended" : "resumed");
        }
        return 0;
    case INPUT:
        return reply(ctxt, &s_input, sizeof s_input);
    case RUMBLE:
        if (!write) {
            return reply(ctxt, s_rumble, sizeof s_rumble);
        }
        if (len != sizeof s_rumble) {
            return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
        }
        memcpy(s_rumble, in, sizeof s_rumble);
        console_printf("rumble strong=%u weak=%u\r\n", s_rumble[0], s_rumble[1]);
        return 0;
    case INPUT_REF:
        return reply(ctxt, input_ref, sizeof input_ref);
    case RUMBLE_REF:
        return reply(ctxt, rumble_ref, sizeof rumble_ref);
    case MANUFACTURER:
        return reply(ctxt, "Example", 7);
    case MODEL:
        return reply(ctxt, NAME, strlen(NAME));
    case PNP_ID:
        return reply(ctxt, s_pnp_id, sizeof s_pnp_id);
    }
    return BLE_ATT_ERR_UNLIKELY;
}

#define CHR(uuid16, what, fl) \
    .uuid = BLE_UUID16_DECLARE(uuid16), .access_cb = on_access, \
    .arg = (void *)(what), .flags = (fl)
#define REPORT_REFERENCE(what) \
    .descriptors = (struct ble_gatt_dsc_def[]) { { \
        .uuid = BLE_UUID16_DECLARE(0x2908), .att_flags = BLE_ATT_F_READ, \
        .access_cb = on_access, .arg = (void *)(what), \
    }, { 0 } }
#define READ_ENCRYPTED  (BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_READ_ENC)
#define WRITE_ENCRYPTED (BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_WRITE_NO_RSP | \
                         BLE_GATT_CHR_F_WRITE_ENC)

static const struct ble_gatt_svc_def s_services[] = {
    {   /* Human Interface Device */
        .type = BLE_GATT_SVC_TYPE_PRIMARY,
        .uuid = BLE_UUID16_DECLARE(0x1812),
        .characteristics = (struct ble_gatt_chr_def[]) {
            { CHR(0x2A4A, HID_INFO, READ_ENCRYPTED) },
            { CHR(0x2A4B, REPORT_MAP, READ_ENCRYPTED) },
            { CHR(0x2A4E, PROTOCOL_MODE, READ_ENCRYPTED | BLE_GATT_CHR_F_WRITE_NO_RSP) },
            { CHR(0x2A4C, CONTROL_POINT, BLE_GATT_CHR_F_WRITE_NO_RSP) },
            { CHR(0x2A4D, INPUT, READ_ENCRYPTED | BLE_GATT_CHR_F_NOTIFY),
              .val_handle = &s_input_handle, REPORT_REFERENCE(INPUT_REF) },
            { CHR(0x2A4D, RUMBLE, READ_ENCRYPTED | WRITE_ENCRYPTED),
              REPORT_REFERENCE(RUMBLE_REF) },
            { 0 },
        },
    },
    {   /* Device Information */
        .type = BLE_GATT_SVC_TYPE_PRIMARY,
        .uuid = BLE_UUID16_DECLARE(0x180A),
        .characteristics = (struct ble_gatt_chr_def[]) {
            { CHR(0x2A29, MANUFACTURER, BLE_GATT_CHR_F_READ) },
            { CHR(0x2A24, MODEL, BLE_GATT_CHR_F_READ) },
            { CHR(0x2A50, PNP_ID, BLE_GATT_CHR_F_READ) },
            { 0 },
        },
    },
    { 0 },
};

/* --- buttons --------------------------------------------------------------- */

#define SAMPLE_MS   8
static const uint8_t s_pins[] = { 11, 12, 24, 25 };     /* port 0 */
static struct ble_npl_callout s_sample;
static unsigned s_last, s_pressed;      /* bit n: button n + 1 */

static void
buttons_init(void)
{
    unsigned i;

    for (i = 0; i < sizeof s_pins; i++) {
        NRF_P0->PIN_CNF[s_pins[i]] =
            GPIO_PIN_CNF_PULL_Pullup << GPIO_PIN_CNF_PULL_Pos;  /* input, connected */
    }
    for (i = 0; i < 640; i++) {     /* let the pull-ups charge the lines: over 10 us */
        __NOP();
    }
}

static unsigned
buttons_read(void)
{
    uint32_t in = NRF_P0->IN;
    unsigned pressed = 0;
    unsigned i;

    for (i = 0; i < sizeof s_pins; i++) {
        if ((in & 1UL << s_pins[i]) == 0) {
            pressed |= 1u << i;
        }
    }
    return pressed;
}

static void
send_input(void)
{
    struct os_mbuf *om;
    int rc;

    console_printf("input x=%d y=%d buttons=0x%03x hat=%u", s_input.x, s_input.y,
                   s_input.buttons_hat & 0x0FFF, s_input.buttons_hat >> 12);
    if (s_conn == BLE_HS_CONN_HANDLE_NONE || !s_encrypted || !s_subscribed) {
        console_printf(" (no host listening)\r\n");
        return;
    }
    om = ble_hs_mbuf_from_flat(&s_input, sizeof s_input);
    rc = om != NULL ? ble_gatts_notify_custom(s_conn, s_input_handle, om)
                    : BLE_HS_ENOMEM;
    if (rc == 0) {
        console_printf(" sent\r\n");
    } else {
        console_printf(" failed rc=%d\r\n", rc);
    }
}

static void
on_sample(struct ble_npl_event *ev)
{
    unsigned now = buttons_read();

    (void)ev;
    ble_npl_callout_reset(&s_sample, ble_npl_time_ms_to_ticks32(SAMPLE_MS));
    /* Two equal samples in a row count; that outlasts the contacts' bounce. */
    if (now == s_last && now != s_pressed) {
        s_pressed = now;
        s_input.x = now & 8 ? 127 : 0;
        s_input.buttons_hat = now | (now & 4 ? HAT_UP : HAT_CENTRE) << 12;
        send_input();
    }
    s_last = now;
}

/* --- connection ------------------------------------------------------------ */

static int on_gap(struct ble_gap_event *ev, void *arg);

static void
advertise(void)
{
    static const ble_uuid16_t hid = BLE_UUID16_INIT(0x1812);
    struct ble_hs_adv_fields f = { 0 };
    struct ble_gap_adv_params p = { 0 };
    int rc;

    f.flags = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP;
    f.appearance = APPEARANCE_GAMEPAD;
    f.appearance_is_present = 1;
    f.uuids16 = &hid;
    f.num_uuids16 = 1;
    f.uuids16_is_complete = 1;
    f.name = (const uint8_t *)NAME;
    f.name_len = strlen(NAME);
    f.name_is_complete = 1;
    rc = ble_gap_adv_set_fields(&f);
    assert(rc == 0);

    p.conn_mode = BLE_GAP_CONN_MODE_UND;
    p.disc_mode = BLE_GAP_DISC_MODE_GEN;
    p.itvl_min = BLE_GAP_ADV_ITVL_MS(30);
    p.itvl_max = BLE_GAP_ADV_ITVL_MS(50);
    rc = ble_gap_adv_start(s_own_addr_type, NULL, BLE_HS_FOREVER, &p, on_gap, NULL);
    console_printf(rc == 0 ? "advertising as \"%s\"\r\n"
                           : "advertising as \"%s\" failed\r\n", NAME);
}

static int
on_gap(struct ble_gap_event *ev, void *arg)
{
    struct ble_gap_conn_desc d;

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
        s_encrypted = false;
        s_rumble[0] = s_rumble[1] = 0;
        print_disconnected(ev->disconnect.reason);
        advertise();
        return 0;

    case BLE_GAP_EVENT_MTU:
        console_printf("mtu %u\r\n", ev->mtu.value);
        return 0;

    case BLE_GAP_EVENT_ENC_CHANGE:
        if (ble_gap_conn_find(ev->enc_change.conn_handle, &d) == 0) {
            s_encrypted = d.sec_state.encrypted;
        }
        print_encryption(ev->enc_change.conn_handle, ev->enc_change.status);
        return 0;

    case BLE_GAP_EVENT_REPEAT_PAIRING:
        /* A known host lost its keys and pairs anew: forget ours, go on. */
        if (ble_gap_conn_find(ev->repeat_pairing.conn_handle, &d) == 0) {
            ble_store_util_delete_peer(&d.peer_id_addr);
        }
        console_printf("host pairs again, old bond dropped\r\n");
        return BLE_GAP_REPEAT_PAIRING_RETRY;

    case BLE_GAP_EVENT_SUBSCRIBE:
        /* For a bonded host NimBLE restores this from flash by itself. */
        if (ev->subscribe.attr_handle == s_input_handle) {
            s_subscribed = ev->subscribe.cur_notify;
            console_printf("%s input report%s\r\n",
                           s_subscribed ? "subscribed to" : "unsubscribed from",
                           ev->subscribe.reason == BLE_GAP_SUBSCRIBE_REASON_RESTORE
                               ? " (restored from bond)" : "");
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

    buttons_init();
    s_last = s_pressed = buttons_read();
    console_printf("buttons at start 0x%x\r\n", s_pressed);

    rc = ble_svc_gap_device_name_set(NAME);
    assert(rc == 0);
    rc = ble_svc_gap_device_appearance_set(APPEARANCE_GAMEPAD);
    assert(rc == 0);
    rc = ble_gatts_count_cfg(s_services);
    assert(rc == 0);
    rc = ble_gatts_add_svcs(s_services);
    assert(rc == 0);
    ble_svc_bas_init();
}

void
app_ready(uint8_t own_addr_type)
{
    s_own_addr_type = own_addr_type;
    if (s_pressed == 1 && bond_store_count() > 0) {
        bond_store_forget_all();
        console_printf("bonds forgotten\r\n");
    }
    ble_svc_bas_battery_level_set(100);     /* measure your battery here */
    advertise();

    if (s_sample.handle == NULL) {          /* only the first time */
        ble_npl_callout_init(&s_sample, nimble_port_get_dflt_eventq(), on_sample, NULL);
        ble_npl_callout_reset(&s_sample, ble_npl_time_ms_to_ticks32(SAMPLE_MS));
    }
}
