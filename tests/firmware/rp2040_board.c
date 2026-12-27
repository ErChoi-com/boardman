/* RP2040 test firmware on the unmodified Pico SDK (built by tests/test_fwsim_rp2040.py). It prints what the chip's
 * peripherals give it on UART0 (GPIO0 / GPIO1, 115200) and then loops: LED, pot, RC filter, button, keys. */
#include <stdio.h>
#include <string.h>
#include "hardware/adc.h"
#include "hardware/clocks.h"
#include "hardware/flash.h"
#include "hardware/pio.h"
#include "hardware/sync.h"
#include "hardware/pwm.h"
#include "hardware/uart.h"
#include "hardware/watchdog.h"
#include "hardware/i2c.h"
#include "pico/stdlib.h"

volatile uint32_t remote;                       /* written from outside in a test */
static volatile uint32_t irqs, ticks;
static uint8_t __uninitialized_ram(kept)[4];
static void gpio_cb(uint gpio, uint32_t events) { (void)gpio; (void)events; irqs++; }
static bool tick_cb(repeating_timer_t *t) { (void)t; ticks++; return true; }
static void pwm(uint pin, uint16_t top, uint16_t level, float div, bool phase) {
    gpio_set_function(pin, GPIO_FUNC_PWM);
    pwm_config c = pwm_get_default_config();
    pwm_config_set_wrap(&c, top);
    pwm_config_set_clkdiv(&c, div);
    pwm_config_set_phase_correct(&c, phase);
    pwm_init(pwm_gpio_to_slice_num(pin), &c, true);
    pwm_set_gpio_level(pin, level);
}
/* a square wave of 4 state machine cycles: high 2, low 2 */
static void pio_square(uint pin, float div) {
    static uint16_t code[3];
    code[0] = pio_encode_set(pio_pins, 1) | pio_encode_delay(1);
    code[1] = pio_encode_set(pio_pins, 0);
    code[2] = pio_encode_jmp(0);
    static const struct pio_program prog = {.instructions = code, .length = 3, .origin = -1};
    uint at = pio_add_program(pio0, &prog);
    pio_sm_config c = pio_get_default_sm_config();
    sm_config_set_set_pins(&c, pin, 1);
    sm_config_set_wrap(&c, at, at + 2);
    sm_config_set_clkdiv(&c, div);
    pio_gpio_init(pio0, pin);
    pio_sm_set_consecutive_pindirs(pio0, 0, pin, 1, true);
    pio_sm_init(pio0, 0, at, &c);
    pio_sm_set_enabled(pio0, 0, true);
}
/* the last 4K of the flash: erase, program a page, read it back through the cache */
#define KEEP (PICO_FLASH_SIZE_BYTES - FLASH_SECTOR_SIZE)
static void flash_test(void) {
    const uint8_t *f = (const uint8_t *)(XIP_BASE + KEEP);
    static uint8_t page[FLASH_PAGE_SIZE];
    for (int i = 0; i < FLASH_PAGE_SIZE; i++) page[i] = (uint8_t)(i * 7 + 3);
    uint32_t s = save_and_disable_interrupts();
    flash_range_erase(KEEP, FLASH_SECTOR_SIZE);
    int blank = f[0] == 0xff && f[4095] == 0xff;
    flash_range_program(KEEP, page, FLASH_PAGE_SIZE);
    restore_interrupts(s);
    printf("flash %d %d %02x\n", blank, memcmp(f, page, FLASH_PAGE_SIZE) == 0, f[256]);
}
int main(void) {
    stdio_init_all();
    printf("boot %d clk %lu\n", watchdog_caused_reboot() ? 2 : 1, (unsigned long)clock_get_hz(clk_sys));
    if (watchdog_caused_reboot()) printf("kept %02x %02x\n", kept[0], *(const uint8_t *)(XIP_BASE + KEEP + 1));
    else flash_test();
    kept[0] = 0xa5;
    gpio_init(25); gpio_set_dir(25, GPIO_OUT);
    gpio_init(15); gpio_pull_up(15);
    gpio_init(14); gpio_pull_down(14);
    sleep_us(10);
    printf("pull %d %d", gpio_get(15), gpio_get(14));
    gpio_set_dir(14, GPIO_OUT); gpio_put(14, 1);
    sleep_us(1);
    printf(" out %d\n", gpio_get(14));
    gpio_set_irq_enabled_with_callback(15, GPIO_IRQ_EDGE_FALL, true, &gpio_cb);
    repeating_timer_t timer;
    add_repeating_timer_ms(-1, tick_cb, NULL, &timer);
    pwm(16, 4999, 1250, 1.0f, false);           /* slice 0 A: clk / 5000, 25 % */
    pwm(18, 999, 300, 2.5f, true);              /* slice 1 A: clk / 2.5 / 2000, 30 % */
    pio_square(20, 25.0f);                      /* clk / 25 / 4 */
    gpio_set_function(5, GPIO_FUNC_PWM);        /* slice 2 counts clk / 125 while GPIO5 is high */
    pwm_config gate = pwm_get_default_config();
    pwm_config_set_clkdiv_mode(&gate, PWM_DIV_B_HIGH);
    pwm_config_set_clkdiv_int(&gate, 125);
    pwm_init(2, &gate, true);
    adc_init();
    adc_gpio_init(26); adc_gpio_init(27);
    adc_select_input(0);
    uint16_t a = adc_read();
    adc_select_input(1);
    uint16_t b = adc_read();
    uint32_t t0 = time_us_32();
    for (int i = 0; i < 100; i++) adc_read();
    printf("adc %u %u us %lu\n", a, b, (unsigned long)(time_us_32() - t0));
    adc_set_round_robin(3); adc_select_input(0);
    uint16_t rr[4];
    for (int i = 0; i < 4; i++) rr[i] = adc_read();
    printf("rr %u %u %u %u\n", rr[0], rr[1], rr[2], rr[3]);
    adc_set_round_robin(0);
    i2c_init(i2c0, 100000);
    uint8_t x;
    printf("i2c %d\n", i2c_read_blocking(i2c0, 0x3c, &x, 1, false));
    printf("ready\n");
    for (;;) {
        uint64_t t = time_us_64();
        gpio_put(25, 1); sleep_ms(5); gpio_put(25, 0); sleep_ms(5);
        adc_select_input(0); a = adc_read();
        adc_select_input(1);
        uint32_t sum = 0;
        for (int i = 0; i < 1000; i++) sum += adc_read();
        pwm_set_gpio_level(16, remote ? remote : a * 5000 / 4096);
        printf("pot %u rc %lu irqs %lu ticks %lu loop %llu gate %u sw %d\n", a, (unsigned long)(sum / 1000),
               (unsigned long)irqs, (unsigned long)ticks, time_us_64() - t, pwm_get_counter(2), !gpio_get(15));
        int c = getchar_timeout_us(0);
        if (c >= 0) printf("got %c\n", c);
        if (c == 'W') watchdog_reboot(0, 0, 10);
    }
}
