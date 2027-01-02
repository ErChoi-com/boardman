/* SPDX-License-Identifier: MIT
 * The pocket gamepad for Adafruit's start program (github.com/adafruit/Adafruit_nRF52_Bootloader, folder src/boards/pocket_pad).
 *
 * No button on purpose: HOME also switches the gamepad on, and would end up here each time. The gamepad's own program
 * asks for the drive when HOME is held while the cable goes in. Without a program the drive comes up by itself, and two
 * touches of RESET to ground (pin 4 of the 5-pin header) within half a second bring it up too. */
#ifndef POCKET_PAD_H
#define POCKET_PAD_H

#include "pocket_pins.h" /* LED_PRIMARY_PIN, made from design/pins.py by build.sh */

#define LEDS_NUMBER  1
#define LED_STATE_ON 1

#define BLEDIS_MANUFACTURER "Boardman"
#define BLEDIS_MODEL        "Pocket Pad"

/* pid.codes' number for private tests, as in the gamepad itself */
#define USB_DESC_VID          0x1209
#define USB_DESC_UF2_PID      0x0001
#define USB_DESC_CDC_ONLY_PID 0x0001

#define UF2_PRODUCT_NAME "Boardman Pocket Pad"
#define UF2_VOLUME_LABEL "POCKETPAD"
#define UF2_BOARD_ID     "nRF52840-pocket-pad"
#define UF2_INDEX_URL    "https://github.com/ErChoi-com/boardman"

#endif
