/* Minimal USB full-speed HID gamepad device for the STM32F072 USB peripheral (polled, no interrupts).
   EP0: control, 64 bytes. EP1 IN: 7-byte gamepad report, EP1 OUT: 1-byte rumble level. */
#include "regs.h"
#include "usb.h"

/* EPnR bits */
#define EP_CTR_RX   0x8000u
#define EP_DTOG_RX  0x4000u
#define EP_STAT_RX  0x3000u
#define EP_SETUP    0x0800u
#define EP_TYPE     0x0600u
#define EP_KIND     0x0100u
#define EP_CTR_TX   0x0080u
#define EP_DTOG_TX  0x0040u
#define EP_STAT_TX  0x0030u
#define EP_EA       0x000Fu
#define EP_MASK     (EP_CTR_RX | EP_SETUP | EP_TYPE | EP_KIND | EP_CTR_TX | EP_EA)
#define EP_T_CONTROL   0x0200u
#define EP_T_INTERRUPT 0x0600u
#define STAT_DISABLED 0u
#define STAT_STALL    1u
#define STAT_NAK      2u
#define STAT_VALID    3u

/* CNTR / ISTR bits */
#define CNTR_FRES   0x0001u
#define CNTR_PDWN   0x0002u
#define CNTR_RESETM 0x0400u
#define CNTR_CTRM   0x8000u
#define ISTR_CTR    0x8000u
#define ISTR_RESET  0x0400u
#define ISTR_DIR    0x0010u
#define ISTR_EPID   0x000Fu
#define BCDR_DPPU   0x8000u

/* packet memory layout (byte offsets in PMA) */
#define BT_EP0      0x00u
#define BT_EP1      0x08u
#define EP0_TX_BUF  0x40u
#define EP0_RX_BUF  0x80u
#define EP1_TX_BUF  0xC0u
#define EP1_RX_BUF  0x100u
#define RX_COUNT_64 0x8400u  /* BL_SIZE=1 (32-byte blocks), NUM_BLOCK=1 -> 64 bytes */

volatile uint8_t usb_rumble_level;
volatile uint8_t usb_rumble_new;

static volatile uint16_t *pma16(uint16_t off) { return (volatile uint16_t *)(USB_PMA + off); }

static void pma_write(uint16_t off, const uint8_t *src, uint16_t n)
{
    volatile uint16_t *p = pma16(off);
    for (uint16_t i = 0; i < n; i += 2) {
        uint16_t w = src[i];
        if (i + 1 < n) w |= (uint16_t)src[i + 1] << 8;
        *p++ = w;
    }
}

static void pma_read(uint16_t off, uint8_t *dst, uint16_t n)
{
    volatile uint16_t *p = pma16(off);
    for (uint16_t i = 0; i < n; i += 2) {
        uint16_t w = *p++;
        dst[i] = (uint8_t)w;
        if (i + 1 < n) dst[i + 1] = (uint8_t)(w >> 8);
    }
}

#define BT_ADDR_TX(bt)  (*pma16((bt) + 0))
#define BT_COUNT_TX(bt) (*pma16((bt) + 2))
#define BT_ADDR_RX(bt)  (*pma16((bt) + 4))
#define BT_COUNT_RX(bt) (*pma16((bt) + 6))

static void ep_set_stat_tx(int ep, uint32_t stat)
{
    uint32_t v = USB_EPR(ep) & (EP_MASK | EP_STAT_TX);
    v ^= (stat << 4);
    USB_EPR(ep) = v | EP_CTR_RX | EP_CTR_TX;
}

static void ep_set_stat_rx(int ep, uint32_t stat)
{
    uint32_t v = USB_EPR(ep) & (EP_MASK | EP_STAT_RX);
    v ^= (stat << 12);
    USB_EPR(ep) = v | EP_CTR_RX | EP_CTR_TX;
}

static void ep_clear_ctr_rx(int ep) { USB_EPR(ep) = (USB_EPR(ep) & EP_MASK & ~EP_CTR_RX) | EP_CTR_TX; }
static void ep_clear_ctr_tx(int ep) { USB_EPR(ep) = (USB_EPR(ep) & EP_MASK & ~EP_CTR_TX) | EP_CTR_RX; }

/* ---------------- descriptors ---------------- */
static const uint8_t hid_report_desc[] = {
    0x05, 0x01,        /* Usage Page (Generic Desktop) */
    0x09, 0x05,        /* Usage (Game Pad) */
    0xA1, 0x01,        /* Collection (Application) */
    0x05, 0x09,        /*   Usage Page (Button) */
    0x19, 0x01,        /*   Usage Minimum (1) */
    0x29, 0x0A,        /*   Usage Maximum (10): A B X Y L R Select Start Stick Stick2 */
    0x15, 0x00,        /*   Logical Minimum (0) */
    0x25, 0x01,        /*   Logical Maximum (1) */
    0x75, 0x01,        /*   Report Size (1) */
    0x95, 0x0A,        /*   Report Count (10) */
    0x81, 0x02,        /*   Input (Data,Var,Abs) */
    0x75, 0x06,        /*   Report Size (6) padding */
    0x95, 0x01,
    0x81, 0x03,        /*   Input (Const) */
    0x05, 0x01,        /*   Usage Page (Generic Desktop) */
    0x09, 0x39,        /*   Usage (Hat switch) = D-pad */
    0x15, 0x00, 0x25, 0x07,        /* Logical 0..7 */
    0x35, 0x00, 0x46, 0x3B, 0x01,  /* Physical 0..315 */
    0x65, 0x14,        /*   Unit (degrees) */
    0x75, 0x04, 0x95, 0x01,
    0x81, 0x42,        /*   Input (Data,Var,Abs,Null) */
    0x65, 0x00,        /*   Unit (none) */
    0x75, 0x04, 0x95, 0x01,
    0x81, 0x03,        /*   Input (Const) padding */
    0x09, 0x30,        /*   Usage (X) */
    0x09, 0x31,        /*   Usage (Y) */
    0x09, 0x33,        /*   Usage (Rx): right stick */
    0x09, 0x34,        /*   Usage (Ry) */
    0x15, 0x00, 0x26, 0xFF, 0x00,  /* Logical 0..255 */
    0x75, 0x08, 0x95, 0x04,
    0x81, 0x02,        /*   Input (Data,Var,Abs) */
    0x06, 0x00, 0xFF,  /*   Usage Page (Vendor) */
    0x09, 0x01,        /*   Usage (rumble level) */
    0x15, 0x00, 0x26, 0xFF, 0x00,
    0x75, 0x08, 0x95, 0x01,
    0x91, 0x02,        /*   Output (Data,Var,Abs) */
    0xC0               /* End Collection */
};

static const uint8_t dev_desc[18] = {
    18, 1, 0x00, 0x02, 0, 0, 0, 64,
    0x09, 0x12, 0x01, 0x47,     /* VID 0x1209 (pid.codes), PID 0x4701: placeholder, get a real PID before shipping */
    0x00, 0x01, 1, 2, 3, 1
};

#define CFG_LEN (9 + 9 + 9 + 7 + 7)
static const uint8_t cfg_desc[CFG_LEN] = {
    9, 2, CFG_LEN, 0, 1, 1, 0, 0x80, 100,         /* config: bus powered, 200 mA (units of 2 mA; about 160 with rumble at full) */
    9, 4, 0, 0, 2, 3, 0, 0, 0,                   /* interface 0: HID, 2 endpoints */
    9, 0x21, 0x11, 0x01, 0, 1, 0x22, sizeof(hid_report_desc), 0, /* HID descriptor */
    7, 5, 0x81, 3, 64, 0, 1,                     /* EP1 IN interrupt, 1 ms */
    7, 5, 0x01, 3, 64, 0, 8                      /* EP1 OUT interrupt, 8 ms */
};

static const uint8_t str0[] = { 4, 3, 0x09, 0x04 };

/* builds a string descriptor from ASCII into buf, returns length */
static uint16_t make_str(uint8_t *buf, const char *s)
{
    uint16_t n = 2;
    while (*s && n < 62) { buf[n++] = (uint8_t)*s++; buf[n++] = 0; }
    buf[0] = (uint8_t)n; buf[1] = 3;
    return n;
}

/* ---------------- control transfers ---------------- */
static uint8_t  ctl_buf[64];
static const uint8_t *tx_ptr;
static uint16_t tx_left;
static uint8_t  tx_zlp;
static uint8_t  pending_addr;
static uint8_t  configured;
static uint8_t  expect_set_report;
static uint8_t  ep1_busy;
static uint8_t  idle_rate;
static uint8_t  last_report[HID_REPORT_LEN];

int usb_configured(void) { return configured; }

static void ep0_send_chunk(void)
{
    uint16_t n = tx_left > 64 ? 64 : tx_left;
    pma_write(EP0_TX_BUF, tx_ptr, n);
    BT_COUNT_TX(BT_EP0) = n;
    tx_ptr += n;
    tx_left -= n;
    if (n < 64) tx_zlp = 0;
    ep_set_stat_tx(0, STAT_VALID);
}

static void ep0_send(const uint8_t *d, uint16_t len, uint16_t wlength)
{
    if (len > wlength) len = wlength;
    tx_ptr = d;
    tx_left = len;
    tx_zlp = (len < wlength) && (len % 64 == 0);
    ep0_send_chunk();
    ep_set_stat_rx(0, STAT_VALID);   /* host's status OUT */
}

static void ep0_zlp(void)
{
    BT_COUNT_TX(BT_EP0) = 0;
    tx_left = 0; tx_zlp = 0;
    ep_set_stat_tx(0, STAT_VALID);
}

static void ep0_stall(void)
{
    ep_set_stat_tx(0, STAT_STALL);
    ep_set_stat_rx(0, STAT_VALID);
}

static void configure_ep1(void)
{
    USB_EPR(1) = EP_T_INTERRUPT | 1u;                      /* fresh: toggles 0, status disabled */
    ep_set_stat_tx(1, STAT_NAK);
    ep_set_stat_rx(1, STAT_VALID);
    ep1_busy = 0;
}

static void handle_setup(void)
{
    uint8_t s[8];
    pma_read(EP0_RX_BUF, s, 8);
    uint8_t  bmRequestType = s[0], bRequest = s[1];
    uint16_t wValue = s[2] | (s[3] << 8);
    uint16_t wIndex = s[4] | (s[5] << 8);
    uint16_t wLength = s[6] | (s[7] << 8);
    (void)wIndex;

    if (bmRequestType == 0x80 && bRequest == 6) {            /* GET_DESCRIPTOR (device) */
        uint8_t type = wValue >> 8, idx = wValue & 0xFF;
        if (type == 1) { ep0_send(dev_desc, sizeof dev_desc, wLength); return; }
        if (type == 2) { ep0_send(cfg_desc, sizeof cfg_desc, wLength); return; }
        if (type == 3) {
            uint16_t n;
            if (idx == 0) { ep0_send(str0, sizeof str0, wLength); return; }
            if (idx == 1) n = make_str(ctl_buf, "DIY");
            else if (idx == 2) n = make_str(ctl_buf, "DIY Gamepad");
            else if (idx == 3) n = make_str(ctl_buf, "0001");
            else { ep0_stall(); return; }
            ep0_send(ctl_buf, n, wLength); return;
        }
        ep0_stall(); return;
    }
    if (bmRequestType == 0x81 && bRequest == 6) {            /* GET_DESCRIPTOR (interface) */
        uint8_t type = wValue >> 8;
        if (type == 0x22) { ep0_send(hid_report_desc, sizeof hid_report_desc, wLength); return; }
        if (type == 0x21) { ep0_send(&cfg_desc[18], 9, wLength); return; }
        ep0_stall(); return;
    }
    if (bmRequestType == 0x00 && bRequest == 5) {            /* SET_ADDRESS: applied after status */
        pending_addr = wValue & 0x7F; ep0_zlp(); return;
    }
    if (bmRequestType == 0x00 && bRequest == 9) {            /* SET_CONFIGURATION */
        configured = (wValue & 0xFF) != 0;
        if (configured) configure_ep1();
        ep0_zlp(); return;
    }
    if (bmRequestType == 0x80 && bRequest == 8) {            /* GET_CONFIGURATION */
        ctl_buf[0] = configured; ep0_send(ctl_buf, 1, wLength); return;
    }
    if ((bmRequestType & 0x7F) <= 2 && bmRequestType & 0x80 && bRequest == 0) { /* GET_STATUS */
        ctl_buf[0] = 0; ctl_buf[1] = 0; ep0_send(ctl_buf, 2, wLength); return;
    }
    if (bmRequestType == 0x81 && bRequest == 10) {           /* GET_INTERFACE */
        ctl_buf[0] = 0; ep0_send(ctl_buf, 1, wLength); return;
    }
    if (bmRequestType == 0x01 && bRequest == 11) { ep0_zlp(); return; }   /* SET_INTERFACE */
    if ((bmRequestType & 0x7F) <= 2 && !(bmRequestType & 0x80) && (bRequest == 1 || bRequest == 3)) {
        ep0_zlp(); return;                                    /* CLEAR/SET_FEATURE: accept */
    }
    /* HID class requests */
    if (bmRequestType == 0x21 && bRequest == 0x0A) { idle_rate = wValue >> 8; ep0_zlp(); return; } /* SET_IDLE */
    if (bmRequestType == 0xA1 && bRequest == 0x02) { ctl_buf[0] = idle_rate; ep0_send(ctl_buf, 1, wLength); return; }
    if (bmRequestType == 0x21 && bRequest == 0x0B) { ep0_zlp(); return; }  /* SET_PROTOCOL */
    if (bmRequestType == 0xA1 && bRequest == 0x01) { ep0_send(last_report, HID_REPORT_LEN, wLength); return; }
    if (bmRequestType == 0x21 && bRequest == 0x09) {         /* SET_REPORT: data stage follows */
        expect_set_report = 1; ep_set_stat_rx(0, STAT_VALID); return;
    }
    ep0_stall();
}

static void usb_reset(void)
{
    USB_BTABLE = 0;
    BT_ADDR_TX(BT_EP0) = EP0_TX_BUF; BT_COUNT_TX(BT_EP0) = 0;
    BT_ADDR_RX(BT_EP0) = EP0_RX_BUF; BT_COUNT_RX(BT_EP0) = RX_COUNT_64;
    BT_ADDR_TX(BT_EP1) = EP1_TX_BUF; BT_COUNT_TX(BT_EP1) = 0;
    BT_ADDR_RX(BT_EP1) = EP1_RX_BUF; BT_COUNT_RX(BT_EP1) = RX_COUNT_64;
    USB_EPR(0) = EP_T_CONTROL;
    ep_set_stat_rx(0, STAT_VALID);
    ep_set_stat_tx(0, STAT_NAK);
    USB_EPR(1) = 0;
    configured = 0; pending_addr = 0; expect_set_report = 0; ep1_busy = 0;
    USB_DADDR = 0x80;                     /* EF, address 0 */
}

void usb_init(void)
{
    RCC_APB1ENR |= (1u << 23);            /* USBEN */
    USB_CNTR = CNTR_FRES;                 /* power up (PDWN=0), keep in reset */
    for (volatile int i = 0; i < 100; i++) { }   /* tSTARTUP ~1 us */
    USB_CNTR = 0;
    USB_ISTR = 0;
    USB_CNTR = CNTR_CTRM | CNTR_RESETM;
    usb_reset();
    USB_BCDR |= BCDR_DPPU;                /* internal 1.5k pull-up on D+: attach */
}

void usb_poll(void)
{
    for (int guard = 0; guard < 8; guard++) {
        uint32_t istr = USB_ISTR;
        if (istr & ISTR_RESET) { USB_ISTR = ~ISTR_RESET & 0xFFFFu; usb_reset(); continue; }
        if (!(istr & ISTR_CTR)) return;
        int ep = istr & ISTR_EPID;
        uint32_t epr = USB_EPR(ep);
        if (ep == 0) {
            if (epr & EP_CTR_TX) {
                ep_clear_ctr_tx(0);
                if (pending_addr) { USB_DADDR = 0x80u | pending_addr; pending_addr = 0; }
                if (tx_left || tx_zlp) ep0_send_chunk();
            }
            if (epr & EP_CTR_RX) {
                if (epr & EP_SETUP) {
                    ep_clear_ctr_rx(0);
                    expect_set_report = 0;
                    handle_setup();
                } else {
                    uint16_t n = BT_COUNT_RX(BT_EP0) & 0x3FF;
                    ep_clear_ctr_rx(0);
                    if (expect_set_report && n >= 1) {
                        uint8_t d[2];
                        pma_read(EP0_RX_BUF, d, 1);
                        usb_rumble_level = d[0]; usb_rumble_new = 1;
                        expect_set_report = 0;
                        ep0_zlp();
                    }
                    ep_set_stat_rx(0, STAT_VALID);
                }
            }
        } else if (ep == 1) {
            if (epr & EP_CTR_TX) { ep_clear_ctr_tx(1); ep1_busy = 0; }
            if (epr & EP_CTR_RX) {
                uint16_t n = BT_COUNT_RX(BT_EP1) & 0x3FF;
                uint8_t d[2];
                if (n >= 1) { pma_read(EP1_RX_BUF, d, 1); usb_rumble_level = d[0]; usb_rumble_new = 1; }
                ep_clear_ctr_rx(1);
                ep_set_stat_rx(1, STAT_VALID);
            }
        } else {
            USB_EPR(ep) = (USB_EPR(ep) & EP_MASK & ~(EP_CTR_RX | EP_CTR_TX));
        }
    }
}

int usb_send_report(const uint8_t *rep, uint16_t len)
{
    for (int i = 0; i < HID_REPORT_LEN && i < len; i++) last_report[i] = rep[i];
    if (!configured || ep1_busy) return 0;
    pma_write(EP1_TX_BUF, rep, len);
    BT_COUNT_TX(BT_EP1) = len;
    ep1_busy = 1;
    ep_set_stat_tx(1, STAT_VALID);
    return 1;
}
