/* RP2040, Pico SDK: what each byte on the serial port asks for, for tests/test_fwsim_rp2040.py.
 * w t m: 64 transfers paced by a 10 kHz PWM's wraps, 64 by a 1 MHz DMA timer, 2000 words as fast as they go: us taken
 * r: four bytes received by DMA      e: a channel without an end, and what the core still does in 1 ms
 * x y o u z: a jump to where there is no memory, one into RAM that holds no code, a load from an odd address, an undefined instruction, a null write
 * s: 100 bytes sent by DMA, which must wait for room in the port's FIFO
 * p: a timer-paced channel switched off for a while and on again      i: one that waits for the I2C
 * d: DMA from an address with nothing behind it */
#include <stdio.h>
#include <string.h>
#include "hardware/dma.h"
#include "hardware/pwm.h"
#include "pico/stdlib.h"

static uint16_t few[64], got[64];
static uint32_t from[2000], to[2000];
static uint8_t rx[5];

static uint32_t timed(int ch, dma_channel_config *c, volatile void *w, const volatile void *r, uint32_t n) {
    uint32_t t = time_us_32();
    dma_channel_configure(ch, c, w, r, n, true);
    dma_channel_wait_for_finish_blocking(ch);
    return time_us_32() - t;
}

int main(void) {
    stdio_init_all();
    for (int i = 0; i < 64; i++) few[i] = (uint16_t)(i * 7 + 1);
    for (int i = 0; i < 2000; i++) from[i] = (uint32_t)i * 2654435761u;
    pwm_config p = pwm_get_default_config();
    pwm_config_set_wrap(&p, 12499);
    pwm_init(1, &p, true);
    int ch = dma_claim_unused_channel(true), tm = dma_claim_unused_timer(true);
    dma_timer_set_fraction(tm, 1, 125);
    printf("ready\n");
    sleep_ms(2);                                    /* wraps before a channel listens don't count for it */
    for (;;) {
        dma_channel_config c = dma_channel_get_default_config(ch);
        int k = getchar();
        uart_default_tx_wait_blocking();
        if (k == 'w') {
            channel_config_set_transfer_data_size(&c, DMA_SIZE_16);
            channel_config_set_dreq(&c, pwm_get_dreq(1));
            printf("w %lu\n", timed(ch, &c, &pwm_hw->slice[1].cc, few, 64));
        } else if (k == 't') {
            channel_config_set_transfer_data_size(&c, DMA_SIZE_16);
            channel_config_set_write_increment(&c, true);
            channel_config_set_dreq(&c, dma_get_timer_dreq(tm));
            uint32_t t = timed(ch, &c, got, few, 64);
            printf("t %lu %d\n", t, memcmp(got, few, sizeof few));
        } else if (k == 'm') {
            channel_config_set_write_increment(&c, true);
            uint32_t t = timed(ch, &c, to, from, 2000);
            printf("m %lu %d\n", t, memcmp(to, from, sizeof from));
        } else if (k == 'r') {
            channel_config_set_transfer_data_size(&c, DMA_SIZE_8);
            channel_config_set_read_increment(&c, false);
            channel_config_set_write_increment(&c, true);
            channel_config_set_dreq(&c, uart_get_dreq(uart0, false));
            dma_channel_configure(ch, &c, rx, &uart_get_hw(uart0)->dr, 4, true);
            dma_channel_wait_for_finish_blocking(ch);
            printf("r %s\n", (char *)rx);
        } else if (k == 'e') {
            channel_config_set_ring(&c, false, 4);
            dma_channel_configure(ch, &c, to, from, 0xffffffffu, true);
            uint32_t n = 0, t = time_us_32();
            while (time_us_32() - t < 1000) n++;
            printf("e %d %d\n", dma_channel_is_busy(ch), n > 1000);
            dma_channel_abort(ch);
        } else if (k == 's') {
            static char out[100];
            for (int i = 0; i < 100; i++) out[i] = (char)('0' + i % 75);
            channel_config_set_transfer_data_size(&c, DMA_SIZE_8);
            channel_config_set_dreq(&c, uart_get_dreq(uart0, true));
            uint32_t t = timed(ch, &c, &uart_get_hw(uart0)->dr, out, 100);
            uart_default_tx_wait_blocking();
            printf("\ns %lu\n", t);
        } else if (k == 'p') {
            channel_config_set_dreq(&c, dma_get_timer_dreq(tm));
            uint32_t t = time_us_32();
            dma_channel_configure(ch, &c, got, few, 32, true);
            busy_wait_us(10);
            hw_clear_bits(&dma_hw->ch[ch].al1_ctrl, DMA_CH0_CTRL_TRIG_EN_BITS);
            uint32_t left = dma_hw->ch[ch].transfer_count;
            busy_wait_us(100);
            left -= dma_hw->ch[ch].transfer_count;
            hw_set_bits(&dma_hw->ch[ch].al1_ctrl, DMA_CH0_CTRL_TRIG_EN_BITS);
            while (dma_channel_is_busy(ch) && time_us_32() - t < 1000) tight_loop_contents();
            printf("p %lu %lu\n", left, time_us_32() - t);
        } else if (k == 'i') {
            channel_config_set_dreq(&c, DREQ_I2C0_TX);
            dma_channel_configure(ch, &c, got, few, 4, true);
            busy_wait_us(10);
            printf("i %d\n", dma_channel_is_busy(ch));
            dma_channel_abort(ch);
        } else if (k == 'd') {
            dma_channel_configure(ch, &c, to, (const void *)0x30000000, 4, true);
            sleep_us(10);
            printf("d on\n");
        } else if (k == 'z') {
            volatile uint32_t at = 0;
            __asm volatile("str %0, [%1]" :: "r"(at), "r"(at));
            printf("z on\n");
        } else if (k == 'o') {
            uint32_t at = (uint32_t)from + 1;
            __asm volatile("ldr %0, [%0]" : "+r"(at));
            printf("o on\n");
        } else if (k == 'u') {
            __asm volatile("udf #1");
            printf("u on\n");
        } else if (k == 'x' || k == 'y') {
            volatile uint32_t at = k == 'x' ? 0x20050001 : 0x20030001;
            ((void (*)(void))at)();
            printf("x on\n");
        }
    }
}
