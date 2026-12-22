/* RP2040, Pico SDK: what is easily left out of a simulator, one line for each, for tests/test_fwsim_rp2040.py. The test
 * holds GPIO26 at 1.0 V and types into uart0 while the firmware doesn't read. */
#include <stdio.h>
#include <string.h>
#include "hardware/adc.h"
#include "hardware/clocks.h"
#include "hardware/flash.h"
#include "hardware/pio.h"
#include "hardware/pio_instructions.h"
#include "hardware/pwm.h"
#include "hardware/resets.h"
#include "hardware/structs/pads_bank0.h"
#include "hardware/structs/rosc.h"
#include "hardware/structs/systick.h"
#include "hardware/structs/xosc.h"
#include "hardware/sync.h"
#include "hardware/watchdog.h"
#include "hardware/xip_cache.h"
#include "pico/stdlib.h"

#define PAGE 0x100000                           /* a megabyte into the flash */
static const uint8_t *const seen = (const uint8_t *)(XIP_BASE + PAGE);
#define SAY(...) do { printf(__VA_ARGS__); uart_default_tx_wait_blocking(); } while (0)

static volatile int ticks;
void isr_systick(void) { ticks++; }

int main(void) {
    uint32_t t, n;
    stdio_init_all();
    if (watchdog_hw->scratch[1]) {
        SAY("again %lx\n", watchdog_hw->scratch[1]);
        watchdog_hw->scratch[1] = 0;
        __breakpoint();
        SAY("past\n");
    }

    /* pads and inputs nobody set up; GPIO22 has 10k to ground on the board */
    gpio_pull_up(20); gpio_set_input_enabled(22, true); gpio_disable_pulls(22); gpio_disable_pulls(21); busy_wait_us(2);
    SAY("pads %lx %d %d %d\n", pads_bank0_hw->io[19], gpio_get(20), gpio_get(22), gpio_get(21));
    /* a block's reset takes its flags, interrupts and queues along */
    gpio_init(3); gpio_set_dir(3, true); gpio_set_irq_enabled(3, GPIO_IRQ_EDGE_RISE, true); gpio_put(3, 1);
    adc_init(); adc_fifo_setup(true, false, 1, false, false); adc_run(true);
    pwm_set_wrap(3, 9); pwm_set_enabled(3, true); pio0->irq_force = 2; pio0->txf[0] = pio0->txf[0] = 0;
    for (n = 0; n < 9; n++) pio0->txf[0] = 0;
    busy_wait_us(20);
    n = !!pwm_hw->intr + !!pio0->irq + !!pio0->fdebug + !!adc_fifo_get_level() + !!io_bank0_hw->proc0_irq_ctrl.ints[0];
    t = RESETS_RESET_ADC_BITS | RESETS_RESET_PWM_BITS | RESETS_RESET_PIO0_BITS | RESETS_RESET_IO_BANK0_BITS;
    uart_default_tx_wait_blocking();
    reset_block(t); unreset_block_wait(t);
    gpio_set_function(0, GPIO_FUNC_UART); gpio_set_function(1, GPIO_FUNC_UART);
    SAY("reset %lu %d\n", n, !!pwm_hw->intr + !!pio0->irq + !!pio0->fdebug + !!adc_fifo_get_level() + !!io_bank0_hw->proc0_irq_ctrl.inte[0]);
    uart_puts(uart0, "dropped by the reset"); reset_block(RESETS_RESET_UART0_BITS); unreset_block_wait(RESETS_RESET_UART0_BITS);
    uart_init(uart0, 115200); SAY("\n");

    SAY("bootsel %lu\n", sio_hw->gpio_hi_in >> 1 & 1);

    /* serial: no pin, seven bits, loopback, an odd rate */
    uart_init(uart1, 9600);
    uart_puts(uart1, "lost");
    uart_tx_wait_blocking(uart1);
    uart_set_format(uart0, 7, 1, UART_PARITY_NONE);
    uart_putc_raw(uart0, 0xC1);
    uart_tx_wait_blocking(uart0);
    uart_set_format(uart0, 8, 1, UART_PARITY_NONE);
    printf("<seven\n");
    uart_tx_wait_blocking(uart0);
    hw_set_bits(&uart_get_hw(uart1)->cr, UART_UARTCR_LBE_BITS);
    uart_putc_raw(uart1, 'L');
    uart_tx_wait_blocking(uart1);
    SAY("loop %c\n", uart_is_readable(uart1) ? uart_getc(uart1) : '-');
    gpio_set_function(8, GPIO_FUNC_UART);
    uart_set_baudrate(uart1, 70000);
    uart_puts(uart1, "odd");
    uart_tx_wait_blocking(uart1);

    /* ADC: the board's volts, the chip's own output and pull on another pin, a 12 MHz clk_adc */
    adc_init(); adc_gpio_init(26);
    int v[3];
    adc_select_input(0); v[0] = adc_read();
    gpio_init(27); gpio_put(27, 1); gpio_set_dir(27, true); adc_select_input(1); v[1] = adc_read();
    gpio_set_dir(27, false); gpio_pull_up(27); v[2] = adc_read();
    printf("adc %d %d %d", v[0], v[1], v[2]);
    clock_configure(clk_adc, 0, CLOCKS_CLK_ADC_CTRL_AUXSRC_VALUE_XOSC_CLKSRC, 12000000, 12000000);
    t = time_us_32();
    for (int i = 0; i < 100; i++) adc_read();
    SAY(" slow %lu\n", time_us_32() - t);

    /* PIO: joined FIFOs hold eight words, and a machine switched off while it waits takes no more */
    static const uint16_t in[] = {0x4060};          /* in null, 32: pushed by itself */
    const struct pio_program p = {.instructions = in, .length = 1, .origin = -1};
    uint at = pio_add_program(pio0, &p);
    pio_sm_config c = pio_get_default_sm_config();
    sm_config_set_wrap(&c, at, at); sm_config_set_in_shift(&c, true, true, 32); sm_config_set_fifo_join(&c, PIO_FIFO_JOIN_RX);
    pio_sm_init(pio0, 0, at, &c);
    pio_sm_set_enabled(pio0, 0, true); busy_wait_us(5); pio_sm_set_enabled(pio0, 0, false);
    for (n = 0; !pio_sm_is_rx_fifo_empty(pio0, 0) && n < 20; n++) pio_sm_get(pio0, 0);
    c = pio_get_default_sm_config(); sm_config_set_fifo_join(&c, PIO_FIFO_JOIN_TX);
    pio_sm_init(pio0, 1, at, &c);
    uint32_t k = 0;
    for (; !pio_sm_is_tx_fifo_full(pio0, 1) && k < 20; k++) pio_sm_put(pio0, 1, k);
    reset_block(RESETS_RESET_PIO0_BITS); unreset_block_wait(RESETS_RESET_PIO0_BITS);
    SAY("fifo %lu %lu %lx\n", n, k, pio0->sm[0].shiftctrl);

    /* PWM: A inverted, one count further on by PH_ADV, and all of it gone after a reset of the block */
    pwm_config w = pwm_get_default_config();
    pwm_config_set_wrap(&w, 999); pwm_config_set_output_polarity(&w, true, false);
    gpio_set_function(16, GPIO_FUNC_PWM); pwm_set_gpio_level(16, 200); pwm_init(0, &w, true); pwm_set_gpio_level(16, 200);
    w = pwm_get_default_config(); pwm_config_set_clkdiv_int(&w, 255);
    pwm_init(1, &w, true); pwm_set_counter(1, 100); pwm_advance_count(1);
    n = pwm_get_counter(1);
    pwm_config_set_wrap(&w, 77); pwm_init(2, &w, true);
    sleep_ms(2);
    printf("pwm %lu", n);
    sleep_ms(2);
    reset_block(RESETS_RESET_PWM_BITS);
    k = resets_hw->reset_done >> RESETS_RESET_PWM_LSB & 1;
    unreset_block_wait(RESETS_RESET_PWM_BITS);
    SAY(" reset %lu %lu %lx\n", k, pwm_hw->slice[2].csr & 1, pwm_hw->slice[2].top);

    /* SysTick on the 1 us tick, the oscillator's random bit, a clock on a pin */
    systick_hw->csr = 0; systick_hw->rvr = 0xffffff; systick_hw->cvr = 0; systick_hw->csr = 1;
    busy_wait_us(2); t = systick_hw->cvr; busy_wait_us(100); t -= systick_hw->cvr;
    for (n = k = 0; k < 64; k++) n += rosc_hw->randombit & 1;
    SAY("tick %lu ones %lu\n", t, n);
    systick_hw->csr = 0; systick_hw->rvr = 999; systick_hw->cvr = 0; ticks = 0; systick_hw->csr = 3;
    busy_wait_us(500); n = ticks; busy_wait_us(3000); systick_hw->csr = 0;
    rosc_hw->ctrl = ROSC_CTRL_ENABLE_VALUE_DISABLE << ROSC_CTRL_ENABLE_LSB;
    SAY("systick %lu %d rosc %lu\n", n, ticks, rosc_hw->status >> 31);
    /* a reload of 0: nothing, from the start and after the last period; then it runs again */
    systick_hw->rvr = 0; systick_hw->cvr = 0; ticks = 0; systick_hw->csr = 3; busy_wait_us(50); n = ticks; k = systick_hw->cvr;
    systick_hw->rvr = 99; busy_wait_us(1050); t = ticks; systick_hw->rvr = 0; busy_wait_us(500);
    SAY("still %lu %lu %lu %lu %lu\n", n, k, t, ticks - t, (uint32_t)systick_hw->cvr); systick_hw->csr = 0;
    clock_gpio_init(21, CLOCKS_CLK_GPOUT0_CTRL_AUXSRC_VALUE_CLK_SYS, 100);

    /* flash: programming only clears bits, a 64k block takes longer than its 16 sectors' commands, a store does nothing */
    static uint8_t page[256];
    t = save_and_disable_interrupts();
    n = time_us_32(); flash_range_erase(PAGE, 0x10000); n = time_us_32() - n;
    memset(page, 0x5a, sizeof page); flash_range_program(PAGE, page, sizeof page);
    memset(page, 0x0f, sizeof page); flash_range_program(PAGE, page, sizeof page);
    restore_interrupts(t);
    printf("flash %lu %x", n / 1000, seen[3]);
    xip_cache_invalidate_all(); xip_cache_invalidate_range(PAGE, 64);
    *(volatile uint32_t *)(seen + 256) = 5;
    *(volatile uint8_t *)(seen + 257) = 0;
    SAY(" store %x\n", seen[257]);

    /* 60 bytes typed while nobody reads, a pin moved more often than a step lists */
    SAY("type\n");
    sleep_ms(20);
    for (n = 0; uart_is_readable(uart0); n++) uart_getc(uart0);
    SAY("typed %lu\n", n);
    gpio_init(6); gpio_set_dir(6, true);
    n = 1;
    for (int i = 0; i < 80000; i++) { n = n * 1103515245u + 12345; gpio_put(6, n >> 16 & 1); }

    xosc_hw->dormant = XOSC_DORMANT_VALUE_DORMANT;
    SAY("awake\n");
    watchdog_hw->scratch[1] = 0xbeef;
    watchdog_reboot(0, 0, 1);
    for (;;) tight_loop_contents();
}
