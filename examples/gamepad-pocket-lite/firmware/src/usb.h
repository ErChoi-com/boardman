/* SPDX-License-Identifier: Apache-2.0 */
#ifndef USB_H
#define USB_H
#include "report.h"

/* plain: the gamepad of pad_report.h, for phones. Otherwise what Windows and Linux take for an Xbox 360 pad. */
int usb_start(bool plain);
void usb_stop(void);
bool usb_in_use(void); /* a computer has set it up. A charger never does */
void usb_send(const struct pad_state *s); /* call it every millisecond */
#endif
