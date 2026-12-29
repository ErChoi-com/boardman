/* Made by boardman from the chip.json of PADIO1: its registers for the firmware. */
#ifndef PADIO1_H
#define PADIO1_H
#include <stdint.h>

/* Yours to write: CS low, send n bytes and put what comes back in their place, CS high. SPI mode 0, highest bit first. */
void padio1_transfer(uint8_t *bytes, int n);

#define PADIO1_NUMBER 0x13  /* padio1_number() of the chip that this header is for */
static inline uint8_t padio1_number(void) { uint8_t b[2] = {0x80, 0}; padio1_transfer(b, 2); return b[1]; }

enum padio1_event { PADIO1_NOTHING = 0, PADIO1_BUTTONS0_ON = 1, PADIO1_BUTTONS1_ON = 2, PADIO1_BUTTONS2_ON = 3, PADIO1_BUTTONS3_ON = 4, PADIO1_BUTTONS4_ON = 5, PADIO1_BUTTONS5_ON = 6, PADIO1_BUTTONS6_ON = 7, PADIO1_BUTTONS7_ON = 8, PADIO1_BUTTONS0_OFF = 9, PADIO1_BUTTONS1_OFF = 10, PADIO1_BUTTONS2_OFF = 11, PADIO1_BUTTONS3_OFF = 12, PADIO1_BUTTONS4_OFF = 13, PADIO1_BUTTONS5_OFF = 14, PADIO1_BUTTONS6_OFF = 15, PADIO1_BUTTONS7_OFF = 16, PADIO1_LEFT_UP = 17, PADIO1_LEFT_DOWN = 18, PADIO1_RIGHT_UP = 19, PADIO1_RIGHT_DOWN = 20 };

/* 1 for each that is on */
static inline uint8_t padio1_buttons_state(void) { uint8_t b[2] = {(uint8_t)(0x80 + 0x01)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
/* steps since power-up */
static inline int16_t padio1_left_position(void) { uint8_t b[3] = {(uint8_t)(0x80 + 0x02)}; padio1_transfer(b, 3); return (int16_t)(b[1] | (uint16_t)b[2] << 8); }
/* steps were too fast to see. Reading it clears it */
static inline uint8_t padio1_left_missed(void) { uint8_t b[2] = {(uint8_t)(0x80 + 0x04)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
/* steps since power-up */
static inline int16_t padio1_right_position(void) { uint8_t b[3] = {(uint8_t)(0x80 + 0x05)}; padio1_transfer(b, 3); return (int16_t)(b[1] | (uint16_t)b[2] << 8); }
/* steps were too fast to see. Reading it clears it */
static inline uint8_t padio1_right_missed(void) { uint8_t b[2] = {(uint8_t)(0x80 + 0x07)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
/* it was silent since this was last read, or it is after power-up: the settings may be lost. Reading it clears it */
static inline uint8_t padio1_guard_was_silent(void) { uint8_t b[2] = {(uint8_t)(0x80 + 0x08)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
/* 1 for each servo that gets pulses */
static inline uint8_t padio1_servo_on(void) { uint8_t b[2] = {(uint8_t)(0x80 + 0x09)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
static inline void padio1_set_servo_on(uint8_t v) { uint8_t b[2] = {(uint8_t)(0x09), (uint8_t)v}; padio1_transfer(b, 2); }
/* 500 us + 8 us for each step: 0 to 250 is 0.5 to 2.5 ms. i: which, 0 to 3 */
static inline uint8_t padio1_servo_width(int i) { uint8_t b[2] = {(uint8_t)(0x80 + 0x0A + i)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
static inline void padio1_set_servo_width(int i, uint8_t v) { uint8_t b[2] = {(uint8_t)(0x0A + i), (uint8_t)v}; padio1_transfer(b, 2); }
/* the oldest event's number, 0 for none. Reading it takes it out */
static inline uint8_t padio1_queue_next(void) { uint8_t b[2] = {(uint8_t)(0x80 + 0x0E)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
/* events came while the queue was full. Reading it clears it */
static inline uint8_t padio1_queue_lost(void) { uint8_t b[2] = {(uint8_t)(0x80 + 0x0F)}; padio1_transfer(b, 2); return (uint8_t)(b[1]); }
#endif
