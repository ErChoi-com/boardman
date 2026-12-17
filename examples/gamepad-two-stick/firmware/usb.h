#ifndef USB_H
#define USB_H
#include <stdint.h>
#include "logic.h"   /* HID_REPORT_LEN */
void usb_init(void);
void usb_poll(void);
int  usb_configured(void);
/* queue an input report on EP1 IN (returns 0 if the endpoint is still busy) */
int  usb_send_report(const uint8_t *rep, uint16_t len);
/* set by the host via an output report (EP1 OUT or SET_REPORT) */
extern volatile uint8_t usb_rumble_level;
extern volatile uint8_t usb_rumble_new;
#endif
