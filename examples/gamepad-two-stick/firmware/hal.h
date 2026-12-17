#ifndef HAL_H
#define HAL_H
#include <stdint.h>

#define SYSCLK_HZ  48000000u
#define RUMBLE_ARR 2399u                 /* 48 MHz / 2400 = 20 kHz */

void     hal_setup(void);                /* clock, pins, UART, ADC, rumble timer */
void     pin_mode(uint32_t port, int pin, uint32_t mode);   /* 0 in, 1 out, 2 AF, 3 analog */
void     pin_pull(uint32_t port, int pin, uint32_t pull);   /* 0 none, 1 up, 2 down */
void     pin_af(uint32_t port, int pin, uint32_t af);
uint16_t hal_buttons(void);              /* logic.h's button bits, pressed = 1 */
uint16_t adc_read(int ch);
uint32_t rumble_set(uint8_t level);      /* capped duty in percent */
void     led(int on);
void     uart_putc(char c);
void     uart_puts(const char *s);
void     uart_hex(uint32_t v, int digits);
void     uart_dec(uint32_t v);
#endif
