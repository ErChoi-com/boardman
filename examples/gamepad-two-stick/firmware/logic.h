/* Gamepad logic with no hardware access: debounce, report building, stick scaling, rumble cap.
   main.c feeds it raw pin and ADC readings once a millisecond; the host property tests
   (tests/test_logic.py) build this file for the PC and call these functions directly. */
#ifndef LOGIC_H
#define LOGIC_H
#include <stdint.h>

/* button order = HID bit order for bits 0..9; the D-pad goes into the hat */
enum { B_A, B_B, B_X, B_Y, B_L, B_R, B_SELECT, B_START, B_STICK, B_STICK2, B_UP, B_DOWN, B_LEFT, B_RIGHT, NBTN };
enum { AX_X, AX_Y, AX_RX, AX_RY, NAXES };

#define HID_REPORT_LEN   7
#define DEBOUNCE_SAMPLES 5u              /* a button changes after this many equal 1 ms samples */
#define RUMBLE_MAX_PCT   60u             /* 3 V coin motor on 5 V */
#define HAT_NULL         8u

typedef struct { uint16_t stable; uint8_t cnt[NBTN]; } debounce_t;

/* one 1 ms sample: bit i of raw = button i pressed; returns the debounced state */
uint16_t debounce_step(debounce_t *d, uint16_t raw);
/* HID hat (0 = up, clockwise, 8 = centred); opposite directions cancel */
uint8_t  hat_from_dpad(int up, int down, int left, int right);
/* 12-bit ADC -> 8-bit axis; invert for axes that grow downward in HID */
uint8_t  axis_to8(uint16_t v12, int invert);
/* rumble level 0..255 (host, or START+SELECT = full) -> duty in percent, capped */
uint8_t  rumble_level(uint16_t stable, uint8_t host_level);
uint32_t rumble_pct(uint8_t level);
typedef struct { debounce_t deb; uint8_t host_level; } app_t;

/* one 1 ms step: raw button bits in, the input report out; returns the rumble level 0..255 */
uint8_t  app_step(app_t *app, uint16_t raw, const uint16_t adc[NAXES], uint8_t rep[HID_REPORT_LEN]);
/* tw-rule: BTN_START + BTN_SELECT => PA6 = max */
/* the 7-byte input report from the debounced buttons and the four 12-bit axes */
void     report_build(uint16_t stable, const uint16_t adc[NAXES], uint8_t rep[HID_REPORT_LEN]);

#endif
