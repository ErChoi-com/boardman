/* Pin map: must match the schematic (checked with tracewright check firmware_pins via pins.json). */
#ifndef BOARD_H
#define BOARD_H
#include "regs.h"
#include "logic.h"

typedef struct { uint32_t port; uint8_t pin; const char *name; } btn_t;

/* Buttons: switch to GND, internal pull-up, pressed = 0 */
#define BTN_UP_PORT     GPIOA_BASE
#define BTN_UP_PIN      2
#define BTN_DOWN_PORT   GPIOA_BASE
#define BTN_DOWN_PIN    3
#define BTN_LEFT_PORT   GPIOA_BASE
#define BTN_LEFT_PIN    4
#define BTN_RIGHT_PORT  GPIOA_BASE
#define BTN_RIGHT_PIN   5
#define STICK_SW_PORT   GPIOA_BASE
#define STICK_SW_PIN    7
#define STICK2_SW_PORT  GPIOA_BASE
#define STICK2_SW_PIN   8
#define BTN_SELECT_PORT GPIOB_BASE
#define BTN_SELECT_PIN  10
#define BTN_START_PORT  GPIOB_BASE
#define BTN_START_PIN   11
#define BTN_L_PORT      GPIOB_BASE
#define BTN_L_PIN       4
#define BTN_R_PORT      GPIOB_BASE
#define BTN_R_PIN       5
#define BTN_A_PORT      GPIOB_BASE
#define BTN_A_PIN       12
#define BTN_B_PORT      GPIOB_BASE
#define BTN_B_PIN       13
#define BTN_X_PORT      GPIOB_BASE
#define BTN_X_PIN       14
#define BTN_Y_PORT      GPIOB_BASE
#define BTN_Y_PIN       15

/* Analog sticks: left PA0 = ADC_IN0 (X), PA1 = ADC_IN1 (Y); right PB0 = ADC_IN8 (X), PB1 = ADC_IN9 (Y) */
#define STICK_X_CH      0
#define STICK_Y_CH      1
#define STICK2_X_CH     8
#define STICK2_Y_CH     9

/* Rumble: PA6 = TIM3_CH1 (AF1) -> 100R -> AO3400A gate; motor from +5V */
#define RUMBLE_PIN      6
/* Status LED: PB8, active high */
#define LED_PIN         8
/* Debug UART: PA9 = USART1_TX (AF1) */
#define UART_TX_PIN     9

/* button pins, in logic.h's order (HID bit order, then the D-pad) */
static const btn_t buttons[NBTN] = {
    { BTN_A_PORT, BTN_A_PIN, "A" },          { BTN_B_PORT, BTN_B_PIN, "B" },
    { BTN_X_PORT, BTN_X_PIN, "X" },          { BTN_Y_PORT, BTN_Y_PIN, "Y" },
    { BTN_L_PORT, BTN_L_PIN, "L" },          { BTN_R_PORT, BTN_R_PIN, "R" },
    { BTN_SELECT_PORT, BTN_SELECT_PIN, "SELECT" }, { BTN_START_PORT, BTN_START_PIN, "START" },
    { STICK_SW_PORT, STICK_SW_PIN, "STICK" },  { STICK2_SW_PORT, STICK2_SW_PIN, "STICK2" },
    { BTN_UP_PORT, BTN_UP_PIN, "UP" },       { BTN_DOWN_PORT, BTN_DOWN_PIN, "DOWN" },
    { BTN_LEFT_PORT, BTN_LEFT_PIN, "LEFT" }, { BTN_RIGHT_PORT, BTN_RIGHT_PIN, "RIGHT" },
};

#endif
