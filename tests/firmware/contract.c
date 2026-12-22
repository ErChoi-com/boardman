/* One behaviour on every chip tracewright simulates, for tests/test_backends.py. main() is common, the chip's part is
 * behind its #ifdef. LED: toggled every 10 ms by an interrupt. PWM: 1 kHz, a quarter high. IN: an input with the chip's
 * pull-up, each edge of it an interrupt. OD: open drain with a pull-up, low while IN is low. BTN: a button to ground on
 * the chip's pull-up. IN2: no pull of the chip's, 10k to the supply on the board. LED2: lit by a low level, always on.
 * On the serial port: "boot", then for each byte received
 *   a, b: one reading of ADC input 1, 2      c: a conversion's time in tenths of a microsecond      n: interrupts so far
 *   i: IN, OD, BTN, IN2 as read      d: ADC input 1 read as a logic level      e: edges seen on IN, falling then rising
 *   m: the variable `cell`      s: 100 dots and the milliseconds they took      l: a fixed loop's time, STM32 only (0.1 us)
 *   u, v: use a peripheral the simulator hasn't got, each another one      x: jumps to where there is nothing      r: resets the chip
 *   h: stops for ever with interrupts off      o: calls itself without end
 *   anything else: comes back plus one */
#include <stdint.h>
static volatile uint32_t ticks, falls, rises;
volatile uint8_t cell = 'A';
static void init(void);
static void put(char c);
static int get(void);               /* -1: nothing */
static uint32_t adc(int second);
static uint32_t conversion(void), loop(void);
static int in(void), od_read(void), btn(void), in2(void), logic(void);
static void od(int low);
static void unknown(int second), crash(void), reset(void);
static uint32_t irqs(void);

#if defined(__AVR__)                /* ATmega328P at 16 MHz: LED PB0, PWM PD5, IN PD2, OD PD3, ADC PC0, PC1, BTN PD4, IN2 PD7, LED2 PB1 */
#include <avr/interrupt.h>
#include <avr/io.h>
#include <avr/wdt.h>
ISR(TIMER1_COMPA_vect) { if (++ticks % 10 == 0) PINB = 1; }
ISR(INT0_vect) { if (PIND & 4) rises++; else falls++; }
static void init(void) {
    MCUSR = 0; wdt_disable();       /* it stays on through its own reset */
    DDRB = 3; DDRD = 1 << 5; PORTD = 1 << 2 | 1 << 3 | 1 << 4;
    EICRA = _BV(ISC00); EIMSK = _BV(INT0);
    OCR1A = 1999; TCCR1B = _BV(WGM12) | _BV(CS11); TIMSK1 = _BV(OCIE1A);
    OCR0A = 249; OCR0B = 62; TCCR0A = _BV(COM0B1) | 3; TCCR0B = _BV(WGM02) | 3;
    UBRR0L = 16; UCSR0A = 2; UCSR0B = 0x18;
    ADMUX = 0x40; ADCSRA = 0x87; adc(0);
    sei();
}
static void put(char c) { while (!(UCSR0A & _BV(UDRE0))) { } UDR0 = c; }
static int get(void) { return UCSR0A & _BV(RXC0) ? UDR0 : -1; }
static uint32_t adc(int second) { ADMUX = 0x40 | second; ADCSRA |= 64; while (ADCSRA & 64) { } return ADC; }
static uint32_t conversion(void) {
    uint16_t a, b;
    cli(); a = TCNT1; adc(0); b = TCNT1; sei();
    return (uint32_t)(b >= a ? b - a : b + 2000 - a) * 5;
}
static int in(void) { return PIND >> 2 & 1; }
static int od_read(void) { return PIND >> 3 & 1; }
static int btn(void) { return PIND >> 4 & 1; }
static int in2(void) { return PIND >> 7 & 1; }
static int logic(void) { return PINC & 1; }
static uint32_t loop(void) { return 0; }
static void od(int low) { if (low) { PORTD &= ~8; DDRD |= 8; } else { DDRD &= ~8; PORTD |= 8; } }
static void unknown(int second) { if (second) TWCR = _BV(TWEN) | _BV(TWINT) | _BV(TWSTA); else SPCR = _BV(SPE) | _BV(MSTR); }
static void crash(void) { ((void (*)(void))0x3F00)(); }
static void reset(void) { wdt_enable(WDTO_15MS); for (;;) { } }
static uint32_t irqs(void) { uint32_t n; cli(); n = ticks; sei(); return n; }


#elif defined(PICO_BOARD)           /* RP2040: LED GPIO25, PWM GPIO16, IN GPIO3, OD GPIO4, ADC GPIO26, 27, BTN GPIO5, IN2 GPIO6, LED2 GPIO7 */
#include "hardware/adc.h"
#include "hardware/i2c.h"
#include "hardware/pwm.h"
#include "hardware/spi.h"
#include "hardware/watchdog.h"
#include "hardware/sync.h"
#include "pico/stdlib.h"
static repeating_timer_t timer;
static bool tick(repeating_timer_t *t) { (void)t; if (++ticks % 10 == 0) gpio_xor_mask(1u << 25); return true; }
static void edge(uint g, uint32_t what) { (void)g; if (what & GPIO_IRQ_EDGE_FALL) falls++; if (what & GPIO_IRQ_EDGE_RISE) rises++; }
static void init(void) {
    gpio_init(25); gpio_set_dir(25, true);
    gpio_init(3); gpio_pull_up(3); gpio_init(4); gpio_pull_up(4);
    gpio_init(5); gpio_pull_up(5); gpio_init(6); gpio_disable_pulls(6); gpio_init(7); gpio_set_dir(7, true);
    busy_wait_us(5);
    gpio_set_irq_enabled_with_callback(3, GPIO_IRQ_EDGE_FALL | GPIO_IRQ_EDGE_RISE, true, edge);
    gpio_set_function(16, GPIO_FUNC_PWM);
    pwm_config c = pwm_get_default_config();
    pwm_config_set_clkdiv_int(&c, 125); pwm_config_set_wrap(&c, 999); pwm_init(0, &c, true); pwm_set_gpio_level(16, 250);
    uart_init(uart0, 115200); gpio_set_function(0, GPIO_FUNC_UART); gpio_set_function(1, GPIO_FUNC_UART);
    adc_init(); adc_gpio_init(26); adc_gpio_init(27);
    add_repeating_timer_us(-1000, tick, 0, &timer);
}
static void put(char c) { uart_putc_raw(uart0, c); }
static int get(void) { return uart_is_readable(uart0) ? uart_getc(uart0) : -1; }
static uint32_t adc(int second) { adc_select_input(second); return adc_read(); }
static uint32_t conversion(void) {
    uint32_t s = save_and_disable_interrupts(), t = time_us_32();
    for (int i = 0; i < 100; i++) adc_read();
    t = time_us_32() - t;
    restore_interrupts(s);
    return t / 10;
}
static int in(void) { return gpio_get(3); }
static int od_read(void) { return gpio_get(4); }
static int btn(void) { return gpio_get(5); }
static int in2(void) { return gpio_get(6); }
static int logic(void) { int v; gpio_set_input_enabled(26, true); busy_wait_us(1); v = gpio_get(26); gpio_set_input_enabled(26, false); return v; }
static uint32_t loop(void) { return 0; }
static void od(int low) { gpio_set_dir(4, low); }
static void crash(void) { ((void (*)(void))0x30000001)(); }
static void reset(void) { watchdog_reboot(0, 0, 0); for (;;) { } }
static void unknown(int second) { uint8_t b = 0; if (second) { spi_init(spi0, 1000000); spi_write_blocking(spi0, &b, 1); return; } i2c_init(i2c0, 100000); i2c_write_timeout_us(i2c0, 0x40, &b, 1, false, 2000); }
static uint32_t irqs(void) { return ticks; }

#else                               /* STM32F072 on its 8 MHz HSI: LED PB0, PWM PA6, IN PA4, OD PB5, ADC PA0, PA1, BTN PB6, IN2 PB7, LED2 PB1 */
#define R(a) (*(volatile uint32_t *)(a))
void SysTick_Handler(void) { if (++ticks % 10 == 0) R(0x48000414) ^= 1; }
static void edge(void) { R(0x40010414) = 1u << 4; if (R(0x48000010) >> 4 & 1) rises++; else falls++; }
static void init(void) {
    ticks = falls = rises = 0; cell = 'A';                                                  /* no start-up code: .bss isn't cleared */
    R(0x40021014) |= 3u << 17; R(0x40021018) |= 1u << 9 | 1u << 14; R(0x4002101C) |= 1u << 1;
    R(0x48000400) = 1u | 1u << 2 | 1u << 10; R(0x4800040C) = 1u << 10 | 1u << 12; R(0x4800000C) = 1u << 8; R(0x48000404) = 1u << 5; R(0x48000418) = 1u << 5;
    R(0x48000020) = 1u << 24; R(0x48000024) = 1u << 4 | 1u << 8;
    R(0x48000000) = (R(0x48000000) & ~(3u << 12 | 3u << 8 | 15u | 15u << 18)) | 2u << 12 | 15u | 10u << 18;
    R(0x40010408) |= 1u << 4; R(0x4001040C) |= 1u << 4; R(0x40010414) = 1u << 4; R(0x40010400) |= 1u << 4;
    R(0xE000E100) = 1u << 7;                                /* EXTI4 is port A's after a reset; both edges; EXTI4_15 */
    R(0x40000428) = 0; R(0x4000042C) = 7999; R(0x40000434) = 2000;
    R(0x40000418) = 6u << 4 | 1u << 3; R(0x40000420) = 1; R(0x40000414) = 1; R(0x40000400) = 1;
    R(0x4001380C) = 69; R(0x40013800) = 0xD;                /* USART1: BRR, TE RE UE */
    R(0x40012414) = 7; R(0x40012428) = 1; R(0x40012408) = 1;    /* ADC: 239.5 cycles of sampling */
    while (!(R(0x40012400) & 1)) { }
    R(0xE000E014) = 7999; R(0xE000E018) = 0; R(0xE000E010) = 7;
}
static void put(char c) { while (!(R(0x4001381C) & 0x80)) { } R(0x40013828) = (uint8_t)c; }
static int get(void) { return R(0x4001381C) & 0x20 ? (int)(R(0x40013824) & 0xFF) : -1; }
static uint32_t adc(int second) { R(0x40012428) = 1u << second; R(0x40012408) |= 4; while (!(R(0x40012400) & 4)) { } return R(0x40012440); }
static uint32_t conversion(void) {
    uint32_t a = R(0xE000E018), b;
    adc(0); b = R(0xE000E018);
    return (a >= b ? a - b : a + 8000 - b) * 10 / 8;
}
static uint32_t loop(void) {
    uint32_t a = R(0xE000E018), b;
    for (volatile int i = 0; i < 300; i++) { }
    b = R(0xE000E018);
    return (a >= b ? a - b : a + 8000 - b) * 10 / 8;
}
static int in(void) { return R(0x48000010) >> 4 & 1; }
static int od_read(void) { return R(0x48000410) >> 5 & 1; }
static int btn(void) { return R(0x48000410) >> 6 & 1; }
static int in2(void) { return R(0x48000410) >> 7 & 1; }
static int logic(void) { int v; R(0x48000000) &= ~3u; v = R(0x48000010) & 1; R(0x48000000) |= 3u; return v; }
static void od(int low) { R(0x48000418) = low ? 1u << 21 : 1u << 5; }
static void unknown(int second) { R(second ? 0x40007800 : 0x40024000) = 1; }     /* the touch controller, HDMI-CEC */
static void crash(void) { ((void (*)(void))0x30000001)(); }
static void reset(void) { R(0xE000ED0C) = 0x05FA0004; for (;;) { } }
static uint32_t irqs(void) { return ticks; }
#endif

#if defined(__AVR__)
#define IRQ_OFF() cli()
#else
#define IRQ_OFF() __asm__ volatile("cpsid i")
#endif
static uint32_t __attribute__((noinline)) deeper(uint32_t n) {
    volatile uint32_t a[8];
    a[n & 7] = n;
    return n == 0xFFFFFFFFu ? 0 : deeper(n + 1) + a[n & 7];
}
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
        if (c == 'a' || c == 'b') { put((char)c); number(adc(c == 'b')); }
        else if (c == 'c') { put('c'); number(conversion()); }
        else if (c == 'n') { put('n'); number(irqs()); }
        else if (c == 'i') { put('i'); put((char)('0' + in())); put((char)('0' + od_read())); put((char)('0' + btn())); put((char)('0' + in2())); put('\n'); }
        else if (c == 'd') { put('d'); put((char)('0' + logic())); put('\n'); }
        else if (c == 'e') { put('e'); number(falls * 100 + rises); }
        else if (c == 'm') { put('m'); put((char)cell); put('\n'); }
        else if (c == 'l') { put('l'); number(loop()); }
        else if (c == 's') { put('s'); uint32_t t = irqs(); for (int i = 0; i < 100; i++) put('.'); number(irqs() - t); }
        else if (c == 'u' || c == 'v') { unknown(c == 'v'); put((char)c); put('\n'); }
        else if (c == 'x') crash();
        else if (c == 'h') { IRQ_OFF(); for (;;) { } }
        else if (c == 'o') number(deeper(1));
        else if (c == 'r') reset();
        else put((char)(c + 1));
    }
}
#if !defined(__AVR__) && !defined(PICO_BOARD)
__attribute__((section(".vectors"), used)) void *const vectors[32] = {(void *)0x20001000, (void *)main, [15] = (void *)SysTick_Handler,
    [16 + 7] = (void *)edge};
#endif
