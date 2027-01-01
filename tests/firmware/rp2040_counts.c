/* The clocks by the frequency counter, and a PIO state machine that waits in `here: jmp x-- here`: how long it takes, what its counter holds when it is
   stopped on the way, and that it goes on from there. */
#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/clocks.h"
#include "hardware/pio.h"

static uint32_t x_of(PIO pio, uint sm)
{
    pio_sm_exec(pio, sm, pio_encode_in(pio_x, 32));
    pio_sm_exec(pio, sm, pio_encode_push(false, false));
    return pio_sm_get(pio, sm);
}

int main(void)
{
    stdio_init_all();
    printf("sys %u peri %u rtc %u\n", (unsigned)frequency_count_khz(CLOCKS_FC0_SRC_VALUE_CLK_SYS), (unsigned)frequency_count_khz(CLOCKS_FC0_SRC_VALUE_CLK_PERI),
           (unsigned)frequency_count_khz(CLOCKS_FC0_SRC_VALUE_CLK_RTC));
    set_sys_clock_48mhz();
    stdio_init_all();
    printf("sys %u usb %u\n", (unsigned)frequency_count_khz(CLOCKS_FC0_SRC_VALUE_CLK_SYS), (unsigned)frequency_count_khz(CLOCKS_FC0_SRC_VALUE_CLK_USB));
    /* pull; mov x, osr; set pins, 1; here: jmp x-- here [3]; set pins, 0 */
    static const uint16_t code[] = {0x80a0, 0xa027, 0xe001, 0x0343, 0xe000};
    static const struct pio_program program = {.instructions = code, .length = 5, .origin = 0};
    pio_add_program(pio0, &program);
    pio_sm_config c = pio_get_default_sm_config();
    sm_config_set_wrap(&c, 0, 4);
    sm_config_set_set_pins(&c, 2, 1);
    sm_config_set_clkdiv(&c, 2);
    pio_gpio_init(pio0, 2);
    pio_sm_set_consecutive_pindirs(pio0, 0, 2, 1, true);
    pio_sm_init(pio0, 0, 0, &c);
    pio_sm_set_enabled(pio0, 0, true);
    pio_sm_put(pio0, 0, 9999);                  /* 10000 times 4 cycles of 24 MHz, and the cycle of set */
    sleep_ms(5);
    pio_sm_put(pio0, 0, 2999);
    while (!gpio_get(2)) {}
    sleep_us(250);
    pio_sm_set_enabled(pio0, 0, false);
    uint32_t first = x_of(pio0, 0);
    sleep_ms(1);
    printf("left %u %u\n", (unsigned)first, (unsigned)x_of(pio0, 0));
    pio_sm_set_enabled(pio0, 0, true);
    for (;;) tight_loop_contents();
}
