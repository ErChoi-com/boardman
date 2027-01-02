/* SPDX-License-Identifier: Apache-2.0
 * The cable. Two gamepads, one at a time: both at once would be two gamepads to Windows and Linux, and every press would
 * count twice.
 *
 * The normal one talks the way an Xbox 360 pad does, under its own name and number. Windows is told by a "Microsoft OS 2.0
 * descriptor" to use its own Xbox driver for it. Linux's driver "xpad" knows the interface by its three class numbers.
 */
#include <zephyr/kernel.h>
#include <zephyr/drivers/hwinfo.h>
#include <zephyr/drivers/usb/udc.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/printk.h>
#include <zephyr/usb/bos.h>
#include <zephyr/usb/class/usbd_hid.h>
#include <zephyr/usb/msos_desc.h>
#include <zephyr/usb/usbd.h>
#include <string.h>
#include "logic.h"
#include "rumble.h"
#include "usb.h"

static atomic_t ready, sending; /* set up by a computer; a report waits for the computer to fetch it */
static bool plain_mode;

/* ---- Xbox 360 way ---- */

#define RUMBLE_LEN 8
#define XBOX_CAPABILITIES 0x01

/* Found in every such pad and read by Windows' driver: the two endpoints with the lengths of their messages. */
struct xbox_desc {
	uint8_t length, type;
	uint16_t version;
	uint8_t kind, flags;
	uint8_t in_address, in_length, in_more[4];
	uint8_t out_type, out_address, out_length, out_more[2];
} __packed;

static struct {
	struct usb_if_descriptor face;
	struct xbox_desc xbox;
	struct usb_ep_descriptor in, out;
	struct usb_desc_header end;
} __packed xbox = {
	.face = {
		.bLength = sizeof(struct usb_if_descriptor), .bDescriptorType = USB_DESC_INTERFACE, .bNumEndpoints = 2,
		.bInterfaceClass = USB_BCC_VENDOR, .bInterfaceSubClass = 0x5D, .bInterfaceProtocol = 0x01,
	},
	.xbox = {
		.length = sizeof(struct xbox_desc), .type = 0x21, .version = sys_cpu_to_le16(0x0100), .kind = 1, .flags = 0x25,
		.in_address = 0x81, .in_length = XINPUT_LEN,
		.out_type = 0x13, .out_address = 0x01, .out_length = RUMBLE_LEN,
	},
	.in = {
		.bLength = sizeof(struct usb_ep_descriptor), .bDescriptorType = USB_DESC_ENDPOINT, .bEndpointAddress = 0x81,
		.bmAttributes = USB_EP_TYPE_INTERRUPT, .wMaxPacketSize = sys_cpu_to_le16(32), .bInterval = 1, /* every ms */
	},
	.out = {
		.bLength = sizeof(struct usb_ep_descriptor), .bDescriptorType = USB_DESC_ENDPOINT, .bEndpointAddress = 0x01,
		.bmAttributes = USB_EP_TYPE_INTERRUPT, .wMaxPacketSize = sys_cpu_to_le16(32), .bInterval = 8,
	},
};
static const struct usb_desc_header *const xbox_list[] = {
	(struct usb_desc_header *)&xbox.face, (struct usb_desc_header *)&xbox.xbox,
	(struct usb_desc_header *)&xbox.in, (struct usb_desc_header *)&xbox.out, NULL,
};

static void *xbox_get_desc(struct usbd_class_data *const c, const enum usbd_speed speed)
{
	return (void *)xbox_list;
}

static void xbox_listen(struct usbd_class_data *const c)
{
	struct net_buf *b = usbd_ep_buf_alloc(c, xbox.out.bEndpointAddress, 32);

	if (b && usbd_ep_enqueue(c, b)) {
		net_buf_unref(b);
	}
}

static int xbox_done(struct usbd_class_data *const c, struct net_buf *const b, const int err)
{
	bool out = ((struct udc_buf_info *)net_buf_user_data(b))->ep == xbox.out.bEndpointAddress;

	if (!out) {
		atomic_set(&sending, 0);
	} else if (!err && b->len >= RUMBLE_LEN && b->data[0] == 0 && b->data[1] == RUMBLE_LEN) {
		rumble_from_host(b->data[3], b->data[4], 0, RUMBLE_STAYS, 0); /* 01 03 xx would be the light ring, which we don't have */
	}
	net_buf_unref(b);
	if (out && !err) {
		xbox_listen(c);
	}
	return 0;
}

/* "What can you do?": the answer looks like a report with a 1 for everything that is there. */
static int xbox_to_host(struct usbd_class_data *const c, const struct usb_setup_packet *const s, struct net_buf *const b)
{
	static const uint8_t controls[XINPUT_LEN] = {
		0x00, 0x14, 0xFF, 0xF7, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF,
	};
	static const uint8_t motors[RUMBLE_LEN] = { 0x00, 0x08, 0x00, 0xFF, 0xFF };

	if (s->bRequest == XBOX_CAPABILITIES && s->RequestType.type == USB_REQTYPE_TYPE_VENDOR) {
		const uint8_t *from = s->wValue == 0x0100 ? controls : motors;
		size_t n = s->wValue == 0x0100 ? sizeof(controls) : sizeof(motors);

		net_buf_add_mem(b, from, MIN(MIN(n, s->wLength), net_buf_tailroom(b)));
	} else {
		errno = -ENOTSUP;
	}
	return 0;
}

static void xbox_enable(struct usbd_class_data *const c)
{
	atomic_set(&sending, 0);
	atomic_set(&ready, 1);
	xbox_listen(c);
}

static void xbox_disable(struct usbd_class_data *const c)
{
	atomic_set(&ready, 0);
}

static int xbox_init(struct usbd_class_data *const c)
{
	return 0;
}

static const struct usbd_class_api xbox_api = {
	.get_desc = xbox_get_desc, .request = xbox_done, .control_to_host = xbox_to_host,
	.enable = xbox_enable, .disable = xbox_disable, .init = xbox_init,
};
USBD_DEFINE_CLASS(xbox_pad, &xbox_api, NULL, NULL);

static bool xbox_send(const uint8_t *report)
{
	struct net_buf *b = usbd_ep_buf_alloc(&xbox_pad, xbox.in.bEndpointAddress, XINPUT_LEN);

	if (!b) {
		return false;
	}
	net_buf_add_mem(b, report, XINPUT_LEN);
	atomic_set(&sending, 1);
	if (usbd_ep_enqueue(&xbox_pad, b)) {
		net_buf_unref(b);
		atomic_set(&sending, 0);
		return false;
	}
	return true;
}

/* ---- Microsoft OS 2.0: "use the driver for XUSB10" ---- */

#define MS_ASKS 0x20 /* the request number Windows shall use, any number */

static const struct {
	struct msosv2_descriptor_set_header head;
	struct msosv2_compatible_id driver;
} __packed ms_set = {
	.head = {
		.wLength = sizeof(struct msosv2_descriptor_set_header), .wDescriptorType = MS_OS_20_SET_HEADER_DESCRIPTOR,
		.dwWindowsVersion = sys_cpu_to_le32(0x06030000), /* from Windows 8.1 on */
		.wTotalLength = sizeof(ms_set),
	},
	.driver = {
		.wLength = sizeof(struct msosv2_compatible_id), .wDescriptorType = MS_OS_20_FEATURE_COMPATIBLE_ID,
		.CompatibleID = { 'X', 'U', 'S', 'B', '1', '0', 0, 0 },
	},
};
static const struct {
	struct usb_bos_platform_descriptor platform;
	struct usb_bos_capability_msos cap;
} __packed ms_hint = {
	.platform = {
		.bLength = sizeof(ms_hint), .bDescriptorType = USB_DESC_DEVICE_CAPABILITY,
		.bDevCapabilityType = USB_BOS_CAPABILITY_PLATFORM,
		/* D8DD60DF-4589-4CC7-9CD2-659D9E648A9F */
		.PlatformCapabilityUUID = { 0xDF, 0x60, 0xDD, 0xD8, 0x89, 0x45, 0xC7, 0x4C,
					    0x9C, 0xD2, 0x65, 0x9D, 0x9E, 0x64, 0x8A, 0x9F },
	},
	.cap = {
		.dwWindowsVersion = sys_cpu_to_le32(0x06030000),
		.wMSOSDescriptorSetTotalLength = sys_cpu_to_le16(sizeof(ms_set)),
		.bMS_VendorCode = MS_ASKS,
	},
};

static int ms_to_host(const struct usbd_context *const u, const struct usb_setup_packet *const s, struct net_buf *const b)
{
	if (s->wIndex != MS_OS_20_DESCRIPTOR_INDEX) {
		return -ENOTSUP;
	}
	net_buf_add_mem(b, &ms_set, MIN(MIN(sizeof(ms_set), s->wLength), net_buf_tailroom(b)));
	return 0;
}
USBD_DESC_BOS_VREQ_DEFINE(ms_desc, sizeof(ms_hint), (void *)&ms_hint, MS_ASKS, ms_to_host, NULL);

/* ---- plain gamepad ---- */

static const struct device *const hid = DEVICE_DT_GET(DT_NODELABEL(cable_hid));
UDC_STATIC_BUF_DEFINE(hid_report, 1 + sizeof(struct pad_in));
BUILD_ASSERT(sizeof(struct pad_in) + 1 <= DT_PROP(DT_NODELABEL(cable_hid), in_report_size) &&
	     sizeof(struct pad_rumble) + 1 <= DT_PROP(DT_NODELABEL(cable_hid), out_report_size));

static void hid_ready(const struct device *d, const bool on)
{
	atomic_set(&sending, 0);
	atomic_set(&ready, on);
}

static void hid_sent(const struct device *d, const uint8_t *const report)
{
	atomic_set(&sending, 0);
}

static int hid_get(const struct device *d, const uint8_t type, const uint8_t id, const uint16_t len, uint8_t *const to)
{
	if (type != HID_REPORT_TYPE_INPUT || id != PAD_REPORT_IN || len < sizeof(struct pad_in) + 1) {
		return -ENOTSUP;
	}
	memcpy(to, hid_report, sizeof(struct pad_in) + 1);
	return sizeof(struct pad_in) + 1;
}

static void hid_rumble(const struct device *d, const uint16_t len, const uint8_t *const from)
{
	struct pad_rumble r = { 0 };

	if (len < 2 || from[0] != PAD_REPORT_RUMBLE) {
		return;
	}
	memcpy(&r, from + 1, MIN(len - 1u, sizeof(r)));
	rumble_plain(&r);
}

static int hid_set(const struct device *d, const uint8_t type, const uint8_t id, const uint16_t len, const uint8_t *const from)
{
	if (type != HID_REPORT_TYPE_OUTPUT || id != PAD_REPORT_RUMBLE) {
		return -ENOTSUP;
	}
	hid_rumble(d, len, from);
	return 0;
}

static const struct hid_device_ops hid_ops = {
	.iface_ready = hid_ready, .input_report_done = hid_sent, .get_report = hid_get, .set_report = hid_set,
	.output_report = hid_rumble,
};

/* ---- the device ---- */

USBD_DEVICE_DEFINE(device, DEVICE_DT_GET(DT_NODELABEL(zephyr_udc0)), PAD_VENDOR_ID, PAD_PRODUCT_ID);
USBD_DESC_LANG_DEFINE(language);
USBD_DESC_MANUFACTURER_DEFINE(maker, "Boardman");
USBD_DESC_PRODUCT_DEFINE(product, PAD_NAME);
USBD_CONFIGURATION_DEFINE(config, USB_SCD_SELF_POWERED, 250, NULL); /* 500 mA: the charger takes that much */

/* The chip's own number and a letter for the mode, so that Windows remembers the two modes apart. */
static char serial_text[2 * 8 + 2];
static struct usbd_desc_node serial = {
	.str = { .utype = USBD_DUT_STRING_SERIAL_NUMBER, .ascii7 = true },
	.ptr = serial_text, .bLength = USB_STRING_DESCRIPTOR_LENGTH(serial_text), .bDescriptorType = USB_DESC_STRING,
};

static int set_up(void)
{
	uint8_t id[8] = { 0 };
	int err;

	hwinfo_get_device_id(id, sizeof(id));
	bin2hex(id, sizeof(id), serial_text, sizeof(serial_text));
	serial_text[2 * sizeof(id)] = plain_mode ? 'P' : 'X';

	err = hid_device_register(hid, pad_report_map, sizeof(pad_report_map), &hid_ops);
	err = err ? err : usbd_add_descriptor(&device, &language);
	err = err ? err : usbd_add_descriptor(&device, &maker);
	err = err ? err : usbd_add_descriptor(&device, &product);
	err = err ? err : usbd_add_descriptor(&device, &serial);
	err = err ? err : usbd_add_configuration(&device, USBD_SPEED_FS, &config);
	err = err ? err : usbd_register_class(&device, plain_mode ? "hid_0" : "xbox_pad", USBD_SPEED_FS, 1);
	err = err ? err : usbd_device_set_bcd_device(&device, plain_mode ? PAD_VERSION + 1 : PAD_VERSION);
	if (!err && !plain_mode) {
		err = usbd_device_set_bcd_usb(&device, USBD_SPEED_FS, 0x0210); /* or nobody asks for the hint */
		err = err ? err : usbd_add_descriptor(&device, &ms_desc);
	}
	usbd_self_powered(&device, true);
	return err ? err : usbd_init(&device);
}

int usb_start(bool plain)
{
	static bool once;
	int err = 0;

	if (!once) {
		plain_mode = plain;
		err = set_up();
		once = !err;
	}
	err = err ? err : usbd_enable(&device);
	if (err) {
		printk("the cable doesn't start, error %d\n", err);
	}
	return err;
}

void usb_stop(void)
{
	atomic_set(&ready, 0);
	usbd_disable(&device);
}

static bool told; /* the host has what usb_send keeps as its last report */

/* Not while the computer sleeps, though its socket may still give power: then the radio takes over. */
bool usb_in_use(void)
{
	bool use = atomic_get(&ready) && !usbd_is_suspended(&device);

	told = told && use;
	return use;
}

void usb_send(const struct pad_state *s)
{
	static uint8_t last[XINPUT_LEN];
	uint8_t now[XINPUT_LEN] = { PAD_REPORT_IN };
	struct pad_in plain;

	if (!atomic_get(&ready)) {
		return;
	}
	if (atomic_get(&sending)) {
		return; /* the next look is newer anyway */
	}
	if (plain_mode) {
		report_plain(s, &plain);
		memcpy(now + 1, &plain, sizeof(plain));
	} else {
		report_xinput(s, now);
	}
	if (told && !memcmp(now, last, sizeof(now))) {
		return;
	}
	memcpy(last, now, sizeof(now));
	if (plain_mode) {
		memcpy(hid_report, now, 1 + sizeof(plain));
		atomic_set(&sending, 1);
		told = !hid_device_submit_report(hid, 1 + sizeof(plain), hid_report);
		if (!told) {
			atomic_set(&sending, 0);
		}
	} else {
		told = xbox_send(now);
	}
}
