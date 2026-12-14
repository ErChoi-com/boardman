/* Firmware for tests/test_board_e2e.py, run in Renode on the board the test draws (STM32F103).
   It says hello on USART1 (PA9), reads the BME280's chip id over I2C1 (PB6/PB7) at the address its
   SDO strap gives (0x76 with SDO to GND), prints it, then blinks the LED on PC13 (active low).
   Build (arm-none-eabi-gcc 13):
     arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -nostdlib -ffreestanding -Wl,-T,fw.ld -Wl,--build-id=none -o fw.elf fw.c
*/
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(a))
#define RCC_APB2ENR REG(0x40021018)
#define RCC_APB1ENR REG(0x4002101C)
#define GPIOB_CRL REG(0x40010C00)
#define GPIOC_CRH REG(0x40011004)
#define GPIOC_BSRR REG(0x40011010)
#define GPIOA_CRH REG(0x40010804)
#define USART1 0x40013800u
#define I2C1 0x40005400u
#define BME280_ADDR 0x76
#define BME280_ID 0xD0
#define TIMEOUT 100000

static void putc_(char c) { while (!(REG(USART1 + 0x00) & (1u << 7))) {} REG(USART1 + 0x04) = (uint8_t)c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void puthex(uint8_t v) { const char *h = "0123456789abcdef"; puts_("0x"); putc_(h[v >> 4]); putc_(h[v & 15]); }

/* wait for an SR1 flag; 0 on time-out or NACK (AF) */
static int wait_sr1(uint32_t bit) {
    for (int i = 0; i < TIMEOUT; i++) {
        uint32_t sr1 = REG(I2C1 + 0x14);
        if (sr1 & bit) return 1;
        if (sr1 & (1u << 10)) return 0;
    }
    return 0;
}

static int bme280_id(void) {
    REG(I2C1 + 0x00) |= 1u << 8;                                  /* START */
    if (!wait_sr1(1u << 0)) return -1;
    REG(I2C1 + 0x10) = BME280_ADDR << 1;                          /* address, write */
    if (!wait_sr1(1u << 1)) return -1;
    (void)REG(I2C1 + 0x18);                                       /* SR2 clears ADDR */
    REG(I2C1 + 0x10) = BME280_ID;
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

static void delay(volatile uint32_t n) { while (n--) {} }

int main(void) {
    RCC_APB2ENR |= (1u << 2) | (1u << 3) | (1u << 4) | (1u << 14);  /* GPIOA, B, C, USART1 */
    RCC_APB1ENR |= 1u << 21;                                         /* I2C1 */
    GPIOA_CRH = (GPIOA_CRH & ~(0xFu << 4)) | (0xBu << 4);           /* PA9: AF push-pull */
    GPIOB_CRL = (GPIOB_CRL & ~(0xFFu << 24)) | (0xFFu << 24);       /* PB6/PB7: AF open drain */
    GPIOC_CRH = (GPIOC_CRH & ~(0xFu << 20)) | (0x2u << 20);         /* PC13: output */
    GPIOC_BSRR = 1u << 13;                                           /* LED off (active low) */
    REG(USART1 + 0x08) = 69;                                         /* 115200 baud at 8 MHz */
    REG(USART1 + 0x0C) = (1u << 13) | (1u << 3);                     /* UE, TE */
    REG(I2C1 + 0x04) = 8;                                            /* 8 MHz APB1 */
    REG(I2C1 + 0x1C) = 40;                                           /* 100 kHz */
    REG(I2C1 + 0x20) = 9;
    REG(I2C1 + 0x00) = (1u << 0) | (1u << 10);                       /* PE, ACK */
    puts_("tracewright e2e: hello\r\n");
    int id = bme280_id();
    if (id < 0) puts_("BME280: no answer\r\n");
    else { puts_("BME280 id "); puthex((uint8_t)id); puts_("\r\n"); }
    for (;;) {
        GPIOC_BSRR = 1u << (13 + 16);                                /* on */
        delay(200000);
        GPIOC_BSRR = 1u << 13;                                       /* off */
        delay(200000);
    }
}

extern uint32_t _estack;
void reset(void) { main(); for (;;) {} }
__attribute__((section(".vectors"), used)) const void *const vectors[2] = {&_estack, (void *)reset};
