/* One behaviour on every chip tracewright simulates, for tests/test_backends.py. main() is common, the chip's part is
 * behind its #ifdef. LED: toggled every 10 ms by an interrupt. PWM: 1 kHz, a quarter high. IN: an input with the chip's
 * pull-up. OD: open drain with a pull-up, low while IN is low. On the serial port: "boot", then for each byte received
 *   a: one ADC reading      c: a conversion's time in tenths of a microsecond      n: interrupts so far
 *   i: IN as read, OD as read      u: uses a peripheral the simulator hasn't got      anything else: comes back plus one */
#include <stdint.h>
static volatile uint32_t ticks;
static void init(void);
static void put(char c);
static int get(void);               /* -1: nothing */
static uint32_t adc(void);
static uint32_t conversion(void);
static int in(void), od_read(void);
static void od(int low);
static void unknown(void);
static uint32_t irqs(void);

#if defined(__AVR__)                /* ATmega328P at 16 MHz: LED PB0, PWM PD5, IN PD2, OD PD3, ADC PC0 */
#include <avr/interrupt.h>
#include <avr/io.h>
ISR(TIMER1_COMPA_vect) { if (++ticks % 10 == 0) PINB = 1; }
static void init(void) {
    DDRB = 1; DDRD = 1 << 5; PORTD = 1 << 2 | 1 << 3;
    OCR1A = 1999; TCCR1B = _BV(WGM12) | _BV(CS11); TIMSK1 = _BV(OCIE1A);
    OCR0A = 249; OCR0B = 62; TCCR0A = _BV(COM0B1) | 3; TCCR0B = _BV(WGM02) | 3;
    UBRR0L = 16; UCSR0A = 2; UCSR0B = 0x18;
    ADMUX = 0x40; ADCSRA = 0x87; adc();
    sei();
}
static void put(char c) { while (!(UCSR0A & _BV(UDRE0))) { } UDR0 = c; }
static int get(void) { return UCSR0A & _BV(RXC0) ? UDR0 : -1; }
static uint32_t adc(void) { ADCSRA |= 64; while (ADCSRA & 64) { } return ADC; }
static uint32_t conversion(void) {
    uint16_t a, b;
    cli(); a = TCNT1; adc(); b = TCNT1; sei();
    return (uint32_t)(b >= a ? b - a : b + 2000 - a) * 5;
}
static int in(void) { return PIND >> 2 & 1; }
static int od_read(void) { return PIND >> 3 & 1; }
static void od(int low) { if (low) { PORTD &= ~8; DDRD |= 8; } else { DDRD &= ~8; PORTD |= 8; } }
static void unknown(void) { SPCR = _BV(SPE) | _BV(MSTR); }
static uint32_t irqs(void) { uint32_t n; cli(); n = ticks; sei(); return n; }

#elif defined(PICO_BOARD)           /* RP2040: LED GPIO25, PWM GPIO16, IN GPIO3, OD GPIO4, ADC GPIO26 */
#include "hardware/adc.h"
#include "hardware/i2c.h"
#include "hardware/pwm.h"
#include "hardware/sync.h"
#include "pico/stdlib.h"
static repeating_timer_t timer;
static bool tick(repeating_timer_t *t) { (void)t; if (++ticks % 10 == 0) gpio_xor_mask(1u << 25); return true; }
static void init(void) {
    gpio_init(25); gpio_set_dir(25, true);
    gpio_init(3); gpio_pull_up(3); gpio_init(4); gpio_pull_up(4);
    gpio_set_function(16, GPIO_FUNC_PWM);
    pwm_config c = pwm_get_default_config();
    pwm_config_set_clkdiv_int(&c, 125); pwm_config_set_wrap(&c, 999); pwm_init(0, &c, true); pwm_set_gpio_level(16, 250);
    uart_init(uart0, 115200); gpio_set_function(0, GPIO_FUNC_UART); gpio_set_function(1, GPIO_FUNC_UART);
    adc_init(); adc_gpio_init(26); adc_select_input(0);
    add_repeating_timer_us(-1000, tick, 0, &timer);
}
static void put(char c) { uart_putc_raw(uart0, c); }
static int get(void) { return uart_is_readable(uart0) ? uart_getc(uart0) : -1; }
static uint32_t adc(void) { return adc_read(); }
static uint32_t conversion(void) {
    uint32_t s = save_and_disable_interrupts(), t = time_us_32();
    for (int i = 0; i < 100; i++) adc_read();
    t = time_us_32() - t;
    restore_interrupts(s);
    return t / 10;
}
static int in(void) { return gpio_get(3); }
static int od_read(void) { return gpio_get(4); }
static void od(int low) { gpio_set_dir(4, low); }
static void unknown(void) { uint8_t b = 0; i2c_init(i2c0, 100000); i2c_write_timeout_us(i2c0, 0x40, &b, 1, false, 2000); }
static uint32_t irqs(void) { return ticks; }

#else                               /* STM32F072 on its 8 MHz HSI: LED PB0, PWM PA6, IN PB4, OD PB5, ADC PA0, USART1 */
#define R(a) (*(volatile uint32_t *)(a))
void SysTick_Handler(void) { if (++ticks % 10 == 0) R(0x48000414) ^= 1; }
static void init(void) {
    ticks = 0;                                                  /* no start-up code: .bss isn't cleared */
    R(0x40021014) |= 3u << 17; R(0x40021018) |= 1u << 9 | 1u << 14; R(0x4002101C) |= 1u << 1;
    R(0x48000400) = 1u | 1u << 10; R(0x4800040C) = 1u << 8 | 1u << 10; R(0x48000404) = 1u << 5; R(0x48000418) = 1u << 5;
    R(0x48000020) = 1u << 24; R(0x48000024) = 1u << 4 | 1u << 8;
    R(0x48000000) = (R(0x48000000) & ~(3u << 12 | 3u | 15u << 18)) | 2u << 12 | 3u | 10u << 18;
    R(0x40000428) = 0; R(0x4000042C) = 7999; R(0x40000434) = 2000;
    R(0x40000418) = 6u << 4 | 1u << 3; R(0x40000420) = 1; R(0x40000414) = 1; R(0x40000400) = 1;
    R(0x4001380C) = 69; R(0x40013800) = 0xD;                /* USART1: BRR, TE RE UE */
    R(0x40012414) = 7; R(0x40012428) = 1; R(0x40012408) = 1;    /* ADC: 239.5 cycles of sampling */
    while (!(R(0x40012400) & 1)) { }
    R(0xE000E014) = 7999; R(0xE000E018) = 0; R(0xE000E010) = 7;
}
static void put(char c) { while (!(R(0x4001381C) & 0x80)) { } R(0x40013828) = (uint8_t)c; }
static int get(void) { return R(0x4001381C) & 0x20 ? (int)(R(0x40013824) & 0xFF) : -1; }
static uint32_t adc(void) { R(0x40012408) |= 4; while (!(R(0x40012400) & 4)) { } return R(0x40012440); }
static uint32_t conversion(void) {
    uint32_t a = R(0xE000E018), b;
    adc(); b = R(0xE000E018);
    return (a >= b ? a - b : a + 8000 - b) * 10 / 8;
}
static int in(void) { return R(0x48000410) >> 4 & 1; }
static int od_read(void) { return R(0x48000410) >> 5 & 1; }
static void od(int low) { R(0x48000418) = low ? 1u << 21 : 1u << 5; }
static void unknown(void) { R(0x40024000) = 1; }                /* the touch controller */
static uint32_t irqs(void) { return ticks; }
#endif

static void number(uint32_t v) {
    char d[10];
    int n = 0;
    do d[n++] = (char)('0' + v % 10); while (v /= 10);
    while (n) put(d[--n]);
    put('\n');
}

int main(void) {
    init();
    for (const char *s = "boot\n"; *s;) put(*s++);
    for (;;) {
        od(!in());
        int c = get();
        if (c < 0) continue;
        if (c == 'a') { put('a'); number(adc()); }
        else if (c == 'c') { put('c'); number(conversion()); }
        else if (c == 'n') { put('n'); number(irqs()); }
        else if (c == 'i') { put('i'); put((char)('0' + in())); put((char)('0' + od_read())); put('\n'); }
        else if (c == 'u') { unknown(); put('u'); put('\n'); }
        else put((char)(c + 1));
    }
}
#if !defined(__AVR__) && !defined(PICO_BOARD)
__attribute__((section(".vectors"), used)) void *const vectors[16] = {(void *)0x20001000, (void *)main, [15] = (void *)SysTick_Handler};
#endif
