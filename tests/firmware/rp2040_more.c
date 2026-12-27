/* RP2040, Pico SDK: peripherals whose timing and values can be calculated, one line for each, for
 * tests/test_fwsim_rp2040.py. The test drives GPIO5 and GPIO7 (pulses to count) and types into uart1. */
#include <stdio.h>
#include "hardware/adc.h"
#include "hardware/clocks.h"
#include "hardware/pio.h"
#include "hardware/pio_instructions.h"
#include "hardware/pwm.h"
#include "hardware/spi.h"
#include "hardware/structs/usb.h"
#include "hardware/sync.h"
#include "pico/multicore.h"
#include "pico/stdlib.h"

static volatile uint32_t wraps, samples;
static volatile char heard[9];
static volatile int n_heard;

static void on_wrap(void) { pwm_clear_irq(7); wraps++; }
static void on_adc(void) { while (!adc_fifo_is_empty()) { adc_fifo_get(); samples++; } }
static void on_uart(void) { while (uart_is_readable(uart1)) { char c = uart_getc(uart1); if (n_heard < 8) heard[n_heard++] = c; } }

static void slice(uint pin, bool center, uint div16, uint top, uint a, uint b, bool invert_b) {
    uint s = pwm_gpio_to_slice_num(pin);
    pwm_config c = pwm_get_default_config();
    pwm_config_set_phase_correct(&c, center);
    pwm_config_set_clkdiv_int_frac(&c, div16 >> 4, div16 & 15);
    pwm_config_set_wrap(&c, top);
    pwm_config_set_output_polarity(&c, false, invert_b);
    pwm_init(s, &c, false);
    pwm_set_both_levels(s, a, b);
    pwm_set_enabled(s, true);
}

int main(void) {
    stdio_init_all();
    uint32_t t, u;

    /* pulls and the bus keeper */
    int p[6];
    gpio_init(2); gpio_pull_down(2); busy_wait_us(1); p[0] = gpio_get(2);
    gpio_pull_up(2); busy_wait_us(1); p[1] = gpio_get(2);
    for (int v = 1; v >= 0; v--) {
        gpio_put(2, v); gpio_set_dir(2, true); gpio_set_pulls(2, true, true); busy_wait_us(1);
        gpio_set_dir(2, false); busy_wait_us(1); p[3 - v] = gpio_get(2);
    }
    printf("pulls %d %d keep %d %d\n", p[0], p[1], p[2], p[3]);

    /* uart1, 9600 8E2: 12 bits a byte; 32 in the FIFO and one on its way */
    uart_init(uart1, 9600);
    uart_set_format(uart1, 8, 2, UART_PARITY_EVEN);
    gpio_set_function(8, GPIO_FUNC_UART);
    gpio_set_function(9, GPIO_FUNC_UART);
    t = time_us_32();
    for (int i = 0; i < 40; i++) uart_putc_raw(uart1, 'A' + i % 26);
    u = time_us_32() - t;
    uart_tx_wait_blocking(uart1);
    printf("uart %lu %lu\n", u, time_us_32() - t);
    irq_set_exclusive_handler(UART1_IRQ, on_uart);
    irq_set_enabled(UART1_IRQ, true);
    uart_set_irq_enables(uart1, true, false);

    /* PWM: centre-aligned with one side inverted, a fractional divider, edges counted on the B pins */
    gpio_set_function(16, GPIO_FUNC_PWM); gpio_set_function(17, GPIO_FUNC_PWM); gpio_set_function(12, GPIO_FUNC_PWM);
    slice(16, true, 16, 999, 250, 100, true);
    slice(12, false, 5 * 16 + 5, 2499, 1000, 0, false);
    gpio_set_function(5, GPIO_FUNC_PWM); gpio_set_function(7, GPIO_FUNC_PWM);
    pwm_config c = pwm_get_default_config();
    pwm_config_set_clkdiv_mode(&c, PWM_DIV_B_RISING);
    pwm_init(2, &c, true);
    pwm_config_set_clkdiv_mode(&c, PWM_DIV_B_FALLING);
    pwm_config_set_clkdiv_int(&c, 2);
    pwm_init(3, &c, true);

    gpio_set_function(10, GPIO_FUNC_PWM);
    slice(10, false, 16, 99, 25, 0, false);
    pwm_hw->slice[5].div = 0;                       /* a whole part of 0 divides by 256 */
    gpio_init(3); gpio_pull_down(3);

    /* a level written in the middle of a period counts from the next one; one interrupt a period */
    gpio_set_function(14, GPIO_FUNC_PWM);
    slice(14, false, 125 * 16, 999, 200, 0, false);
    pwm_clear_irq(7);
    irq_set_exclusive_handler(PWM_IRQ_WRAP, on_wrap);
    irq_set_enabled(PWM_IRQ_WRAP, true);
    pwm_set_irq_enabled(7, true);
    while (!wraps) tight_loop_contents();
    while (pwm_get_counter(7) < 100) tight_loop_contents();
    pwm_set_gpio_level(14, 600);
    while (pwm_get_counter(7) < 400) tight_loop_contents();
    int now = gpio_get(14);
    u = wraps;
    while (wraps == u) tight_loop_contents();
    while (pwm_get_counter(7) < 400) tight_loop_contents();
    int then = gpio_get(14);
    t = time_us_32(); u = wraps;
    while (time_us_32() - t < 10000) tight_loop_contents();
    printf("latch %d %d wraps %lu\n", now, then, wraps - u);

    /* ADC: the temperature sensor, and a 10 kHz free run by interrupt */
    adc_init();
    adc_set_temp_sensor_enabled(true);
    adc_select_input(4);
    int temp = adc_read();
    adc_gpio_init(26); adc_select_input(0);
    adc_fifo_setup(true, false, 1, false, false);
    adc_set_clkdiv(4799);
    irq_set_exclusive_handler(ADC_IRQ_FIFO, on_adc);
    adc_irq_set_enabled(true);
    irq_set_enabled(ADC_IRQ_FIFO, true);
    adc_run(true);
    sleep_us(5050);
    adc_run(false);
    printf("temp %d samples %lu\n", temp, samples);

    /* PIO: 16 cycles a period at a divider of 2.5; a machine that waits for its FIFO, and one switched off */
    static const uint16_t wave[] = {0xe000 | 7 << 8 | 1, 0xe000 | 7 << 8 | 0}, follow[] = {0x80a0, 0x6001};
    const struct pio_program pw = {.instructions = wave, .length = 2, .origin = -1}, pf = {.instructions = follow, .length = 2, .origin = -1};
    uint at = pio_add_program(pio0, &pw), to = pio_add_program(pio0, &pf);
    pio_gpio_init(pio0, 20); pio_gpio_init(pio0, 21);
    pio_sm_set_consecutive_pindirs(pio0, 0, 20, 1, true);
    pio_sm_set_consecutive_pindirs(pio0, 1, 21, 1, true);
    pio_sm_config sc = pio_get_default_sm_config();
    sm_config_set_set_pins(&sc, 20, 1); sm_config_set_wrap(&sc, at, at + 1); sm_config_set_clkdiv(&sc, 2.5f);
    pio_sm_init(pio0, 0, at, &sc); pio_sm_set_enabled(pio0, 0, true);
    sc = pio_get_default_sm_config();
    sm_config_set_out_pins(&sc, 21, 1); sm_config_set_wrap(&sc, to, to + 1);
    pio_sm_init(pio0, 1, to, &sc); pio_sm_set_enabled(pio0, 1, true);
    pio_sm_put(pio0, 1, 1); busy_wait_us(1); p[0] = gpio_get(21);
    pio_sm_put(pio0, 1, 0); busy_wait_us(1); p[1] = gpio_get(21);
    pio_sm_set_enabled(pio0, 1, false);
    pio_sm_put(pio0, 1, 1); busy_wait_us(1); p[2] = gpio_get(21);
    printf("pio %d %d %d\n", p[0], p[1], p[2]);

    printf("count\n");
    sleep_ms(20);
    printf("counted %u %u heard %s\n", pwm_get_counter(2), pwm_get_counter(3), (const char *)heard);

    /* SPI: 100 bytes at 1 MHz, nobody answers */
    spi_init(spi0, 1000000);
    uint8_t b[100] = {0xff};
    t = time_us_32();
    spi_read_blocking(spi0, 0x55, b, sizeof b);
    printf("spi %lu %d\n", time_us_32() - t, b[0]);

    /* another clk_sys: sleeps stay as long, a PWM goes with it */
    uart_default_tx_wait_blocking();
    set_sys_clock_khz(48000, true);
    stdio_init_all();
    t = time_us_32();
    sleep_ms(5);
    printf("clk %lu slept %lu\n", clock_get_hz(clk_sys), time_us_32() - t);
    sleep_ms(5);
    usb_hw->main_ctrl = USB_MAIN_CTRL_CONTROLLER_EN_BITS;
    printf("core1\n");
    uart_default_tx_wait_blocking();
    multicore_launch_core1((void (*)(void))main);
    printf("never\n");
    for (;;) __wfi();
}
