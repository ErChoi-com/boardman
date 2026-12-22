/* Firmware for tests/test_board_e2e.py, run in Renode on the board the test draws (STM32F103).
   On USART1 (PA9/PA10) it says hello, reads the BME280 over I2C1 (PB6/PB7) at the address its SDO
   strap gives (0x76 with SDO to GND): its chip id, then one forced temperature reading, compensated
   as the BME280 datasheet (section 4.2.3) gives and printed in hundredths of a degree. Then it
   blinks the LED on PC13 (active low), reports each press and release of the button on PA0 (to
   ground, internal pull-up), and answers each line it receives on USART1 with "echo: <line>".
   The LED pin, the button pin, the UART and the sensor address can be moved with -D, for the
   tests that check a firmware wired differently from the board fails: LED_PIN, BTN_PIN, UART,
   BME280_ADDR.
   Build (arm-none-eabi-gcc 13):
     arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -nostdlib -ffreestanding -Wl,-T,fw.ld -Wl,--build-id=none -o fw.elf fw.c
*/
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(a))
#define RCC_APB2ENR REG(0x40021018)
#define RCC_APB1ENR REG(0x4002101C)
#define GPIOA 0x40010800u
#define GPIOB 0x40010C00u
#define GPIOC 0x40011000u
#define CRL 0x00
#define CRH 0x04
#define IDR 0x08
#define ODR 0x0C
#define BSRR 0x10
#define USART1 0x40013800u
#define USART2 0x40004400u
#define I2C1 0x40005400u
#ifndef LED_PIN
#define LED_PIN 13          /* on GPIOC */
#endif
#ifndef BTN_PIN
#define BTN_PIN 0           /* on GPIOA, 0..7 */
#endif
#ifndef UART
#define UART USART1
#endif
#ifndef BME280_ADDR
#define BME280_ADDR 0x76
#endif
#define BME280_ID 0xD0
#define TIMEOUT 100000
#define BLINK 40000         /* loop passes per LED change */

static void putc_(char c) { while (!(REG(UART + 0x00) & (1u << 7))) {} REG(UART + 0x04) = (uint8_t)c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void puthex(uint8_t v) { const char *h = "0123456789abcdef"; puts_("0x"); putc_(h[v >> 4]); putc_(h[v & 15]); }
static void putdec(int32_t v) {
    char b[12];
    int i = 0;
    if (v < 0) { putc_('-'); v = -v; }
    do { b[i++] = (char)('0' + v % 10); v /= 10; } while (v);
    while (i) putc_(b[--i]);
}

/* wait for an SR1 flag; 0 on time-out or NACK (AF, which is cleared and the bus stopped) */
static int wait_sr1(uint32_t bit) {
    for (int i = 0; i < TIMEOUT; i++) {
        uint32_t sr1 = REG(I2C1 + 0x14);
        if (sr1 & bit) return 1;
        if (sr1 & (1u << 10)) { REG(I2C1 + 0x14) = 0; REG(I2C1 + 0x00) |= 1u << 9; return 0; }
    }
    return 0;
}

/* one register byte, or -1 if the sensor doesn't answer */
static int rd(uint8_t reg) {
    REG(I2C1 + 0x00) |= 1u << 10;                                 /* ACK */
    REG(I2C1 + 0x00) |= 1u << 8;                                  /* START */
    if (!wait_sr1(1u << 0)) return -1;
    REG(I2C1 + 0x10) = BME280_ADDR << 1;                          /* address, write */
    if (!wait_sr1(1u << 1)) return -1;
    (void)REG(I2C1 + 0x18);                                       /* SR2 clears ADDR */
    REG(I2C1 + 0x10) = reg;
    if (!wait_sr1(1u << 7)) return -1;                             /* TXE */
    REG(I2C1 + 0x00) |= 1u << 8;                                  /* repeated START */
    if (!wait_sr1(1u << 0)) return -1;
    REG(I2C1 + 0x10) = (BME280_ADDR << 1) | 1;                    /* address, read */
    if (!wait_sr1(1u << 1)) return -1;
    REG(I2C1 + 0x00) &= ~(1u << 10);                              /* one byte: NACK it */
    (void)REG(I2C1 + 0x18);
    REG(I2C1 + 0x00) |= 1u << 9;                                  /* STOP */
    if (!wait_sr1(1u << 6)) return -1;                             /* RXNE */
    return (int)(REG(I2C1 + 0x10) & 0xFF);
}

static int wr(uint8_t reg, uint8_t v) {
    REG(I2C1 + 0x00) |= 1u << 8;
    if (!wait_sr1(1u << 0)) return -1;
    REG(I2C1 + 0x10) = BME280_ADDR << 1;
    if (!wait_sr1(1u << 1)) return -1;
    (void)REG(I2C1 + 0x18);
    REG(I2C1 + 0x10) = reg;
    if (!wait_sr1(1u << 7)) return -1;
    REG(I2C1 + 0x10) = v;
    if (!wait_sr1(1u << 7)) return -1;
    REG(I2C1 + 0x00) |= 1u << 9;                                  /* STOP */
    return 0;
}

static int rd16(uint8_t reg) {                                   /* little endian, -1 on no answer */
    int lo = rd(reg), hi = rd((uint8_t)(reg + 1));
    return (lo < 0 || hi < 0) ? -1 : (lo | (hi << 8));
}

/* one forced temperature reading in 0.01 degC (BME280 datasheet 4.2.3) */
static void temperature(void) {
    int t1 = rd16(0x88), t2 = rd16(0x8A), t3 = rd16(0x8C);
    if (t1 < 0 || t2 < 0 || t3 < 0 || wr(0xF4, (1u << 5) | 1u) < 0) { puts_("BME280: no reading\r\n"); return; }
    int msb = rd(0xFA), lsb = rd(0xFB), xlsb = rd(0xFC);
    if (msb < 0 || lsb < 0 || xlsb < 0) { puts_("BME280: no reading\r\n"); return; }
    int32_t adc = (msb << 12) | (lsb << 4) | (xlsb >> 4);
    int32_t T1 = (uint16_t)t1, T2 = (int16_t)t2, T3 = (int16_t)t3;
    int32_t v1 = (((adc >> 3) - (T1 << 1)) * T2) >> 11;
    int32_t v2 = (((((adc >> 4) - T1) * ((adc >> 4) - T1)) >> 12) * T3) >> 14;
    int32_t t = ((v1 + v2) * 5 + 128) >> 8;
    puts_("BME280 T ");
    putdec(t);
    puts_(" cC\r\n");
}

int main(void) {
    RCC_APB2ENR |= (1u << 2) | (1u << 3) | (1u << 4) | (1u << 14);  /* GPIOA, B, C, USART1 */
    RCC_APB1ENR |= (1u << 21) | (1u << 17);                          /* I2C1, USART2 */
    REG(GPIOA + CRH) = (REG(GPIOA + CRH) & ~(0xFFu << 4)) | (0x4Bu << 4);   /* PA9 AF push-pull, PA10 input */
    REG(GPIOA + CRL) = (REG(GPIOA + CRL) & ~(0xFu << (4 * BTN_PIN))) | (0x8u << (4 * BTN_PIN));  /* input with */
    REG(GPIOA + ODR) |= 1u << BTN_PIN;                                                          /* pull-up */
    REG(GPIOB + CRL) = (REG(GPIOB + CRL) & ~(0xFFu << 24)) | (0xFFu << 24);  /* PB6/PB7: AF open drain */
    REG(GPIOC + (LED_PIN < 8 ? CRL : CRH)) =
        (REG(GPIOC + (LED_PIN < 8 ? CRL : CRH)) & ~(0xFu << (4 * (LED_PIN & 7)))) | (0x2u << (4 * (LED_PIN & 7)));
    REG(GPIOC + BSRR) = 1u << LED_PIN;                                 /* LED off (active low) */
    REG(UART + 0x08) = 69;                                             /* 115200 baud at 8 MHz */
    REG(UART + 0x0C) = (1u << 13) | (1u << 3) | (1u << 2);             /* UE, TE, RE */
    REG(I2C1 + 0x04) = 8;                                              /* 8 MHz APB1 */
    REG(I2C1 + 0x1C) = 40;                                             /* 100 kHz */
    REG(I2C1 + 0x20) = 9;
    REG(I2C1 + 0x00) = (1u << 0) | (1u << 10);                         /* PE, ACK */
    puts_("tracewright e2e: hello\r\n");
    int id = rd(BME280_ID);
    if (id < 0) puts_("BME280: no answer\r\n");
    else { puts_("BME280 id "); puthex((uint8_t)id); puts_("\r\n"); temperature(); }
    uint32_t n = 0, on = 0, btn = REG(GPIOA + IDR) & (1u << BTN_PIN);
    char line[32];
    int len = 0;
    for (;;) {
        if (++n == BLINK) {
            n = 0;
            on = !on;
            REG(GPIOC + BSRR) = on ? 1u << (LED_PIN + 16) : 1u << LED_PIN;
        }
        uint32_t b = REG(GPIOA + IDR) & (1u << BTN_PIN);
        if (b != btn) { btn = b; puts_(b ? "button released\r\n" : "button pressed\r\n"); }
        if (REG(UART + 0x00) & (1u << 5)) {                            /* RXNE */
            char c = (char)REG(UART + 0x04);
            if (c == '\r' || c == '\n') {
                if (len) { line[len] = 0; puts_("echo: "); puts_(line); puts_("\r\n"); len = 0; }
            } else if (len < (int)sizeof line - 1) {
                line[len++] = c;
            }
        }
    }
}

extern uint32_t _estack;
void reset(void) { main(); for (;;) {} }
__attribute__((section(".vectors"), used)) const void *const vectors[2] = {&_estack, (void *)reset};
