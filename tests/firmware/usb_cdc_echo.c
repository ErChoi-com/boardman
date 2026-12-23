/* CDC-ACM echo on libopencm3's unmodified USB stack: what is typed comes back in capitals.
   Built and run by tests/test_usb.py; libopencm3 (LGPL-3.0-or-later) is fetched, not part of this repository.
   usb_events counts what the stack was told: [0] suspends, [1] resumes, [2] frames. */
#include <stddef.h>
#include <libopencm3/cm3/nvic.h>
#include <libopencm3/stm32/rcc.h>
#include <libopencm3/usb/cdc.h>
#include <libopencm3/usb/usbd.h>

static const struct usb_device_descriptor device = {
	.bLength = USB_DT_DEVICE_SIZE, .bDescriptorType = USB_DT_DEVICE, .bcdUSB = 0x0200,
	.bDeviceClass = USB_CLASS_CDC, .bMaxPacketSize0 = 64, .idVendor = 0x1209, .idProduct = 0x0002,
	.bcdDevice = 0x0200, .iManufacturer = 1, .iProduct = 2, .iSerialNumber = 3, .bNumConfigurations = 1,
};

#define ENDPOINT(address, type, size, every) { .bLength = USB_DT_ENDPOINT_SIZE, .bDescriptorType = USB_DT_ENDPOINT, \
	.bEndpointAddress = address, .bmAttributes = type, .wMaxPacketSize = size, .bInterval = every }
static const struct usb_endpoint_descriptor notify[] = {ENDPOINT(0x83, USB_ENDPOINT_ATTR_INTERRUPT, 16, 255)};
static const struct usb_endpoint_descriptor data[] = {ENDPOINT(0x01, USB_ENDPOINT_ATTR_BULK, 64, 1),
						      ENDPOINT(0x82, USB_ENDPOINT_ATTR_BULK, 64, 1)};

static const struct {
	struct usb_cdc_header_descriptor header;
	struct usb_cdc_call_management_descriptor call;
	struct usb_cdc_acm_descriptor acm;
	struct usb_cdc_union_descriptor both;
} __attribute__((packed)) functional = {
	{sizeof(struct usb_cdc_header_descriptor), CS_INTERFACE, USB_CDC_TYPE_HEADER, 0x0110},
	{sizeof(struct usb_cdc_call_management_descriptor), CS_INTERFACE, USB_CDC_TYPE_CALL_MANAGEMENT, 0, 1},
	{sizeof(struct usb_cdc_acm_descriptor), CS_INTERFACE, USB_CDC_TYPE_ACM, 2},
	{sizeof(struct usb_cdc_union_descriptor), CS_INTERFACE, USB_CDC_TYPE_UNION, 0, 1},
};

static const struct usb_interface_descriptor control_if = {
	.bLength = USB_DT_INTERFACE_SIZE, .bDescriptorType = USB_DT_INTERFACE, .bInterfaceNumber = 0,
	.bNumEndpoints = 1, .bInterfaceClass = USB_CLASS_CDC, .bInterfaceSubClass = USB_CDC_SUBCLASS_ACM,
	.bInterfaceProtocol = USB_CDC_PROTOCOL_AT, .endpoint = notify, .extra = &functional,
	.extralen = sizeof(functional),
};
static const struct usb_interface_descriptor data_if = {
	.bLength = USB_DT_INTERFACE_SIZE, .bDescriptorType = USB_DT_INTERFACE, .bInterfaceNumber = 1,
	.bNumEndpoints = 2, .bInterfaceClass = USB_CLASS_DATA, .endpoint = data,
};
static const struct usb_interface interfaces[] = {
	{.num_altsetting = 1, .altsetting = &control_if}, {.num_altsetting = 1, .altsetting = &data_if}};
static const struct usb_config_descriptor config = {
	.bLength = USB_DT_CONFIGURATION_SIZE, .bDescriptorType = USB_DT_CONFIGURATION, .bNumInterfaces = 2,
	.bConfigurationValue = 1, .bmAttributes = 0x80, .bMaxPower = 50, .interface = interfaces,
};
static const char *const strings[] = {"tracewright", "CDC echo", "0001"};

volatile uint32_t usb_events[3];
static usbd_device *usb;
static uint8_t control_buffer[128];

static enum usbd_request_return_codes on_control(usbd_device *d, struct usb_setup_data *req, uint8_t **buf,
						 uint16_t *len, usbd_control_complete_callback *done)
{
	(void)d; (void)buf; (void)len; (void)done;
	return req->bRequest == USB_CDC_REQ_SET_LINE_CODING || req->bRequest == USB_CDC_REQ_SET_CONTROL_LINE_STATE
		       ? USBD_REQ_HANDLED : USBD_REQ_NOTSUPP;
}

static void on_data(usbd_device *d, uint8_t endpoint)
{
	(void)endpoint;
	char b[64];
	int n = usbd_ep_read_packet(d, 0x01, b, sizeof(b));
	for (int i = 0; i < n; i++)
		if (b[i] >= 'a' && b[i] <= 'z')
			b[i] -= 'a' - 'A';
	if (n)
		usbd_ep_write_packet(d, 0x82, b, n);
}

static void on_configured(usbd_device *d, uint16_t value)
{
	(void)value;
	usbd_ep_setup(d, 0x01, USB_ENDPOINT_ATTR_BULK, 64, on_data);
	usbd_ep_setup(d, 0x82, USB_ENDPOINT_ATTR_BULK, 64, NULL);
	usbd_ep_setup(d, 0x83, USB_ENDPOINT_ATTR_INTERRUPT, 16, NULL);
	usbd_register_control_callback(d, USB_REQ_TYPE_CLASS | USB_REQ_TYPE_INTERFACE,
				       USB_REQ_TYPE_TYPE | USB_REQ_TYPE_RECIPIENT, on_control);
}

static void on_suspend(void) { usb_events[0]++; }
static void on_resume(void) { usb_events[1]++; }
static void on_frame(void) { usb_events[2]++; }

void usb_isr(void) { usbd_poll(usb); }

int main(void)
{
	rcc_clock_setup_in_hsi48_out_48mhz();
	usb = usbd_init(&st_usbfs_v2_usb_driver, &device, &config, strings, 3, control_buffer, sizeof(control_buffer));
	usbd_register_set_config_callback(usb, on_configured);
	usbd_register_suspend_callback(usb, on_suspend);
	usbd_register_resume_callback(usb, on_resume);
	usbd_register_sof_callback(usb, on_frame);
	nvic_enable_irq(NVIC_USB_IRQ);
	for (;;)
		__asm__("nop");
}
