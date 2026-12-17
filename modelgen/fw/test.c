/* Small bring-up test for a generated Renode model: GPIO, timer, ADC, UART.
   Results go to RES (RAM + 0x100), read back by the Renode script. No globals, no startup data. */
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define RES ((volatile uint32_t *)(RAM_BASE + 0x100))
#define TIMEOUT 20000

static void uart_puts(const char *s);
static void delay(void) { for (volatile int i = 0; i < 2000; i++) { } }

#if defined(STM32_NEW)     /* C011, G431, PY32F002A: MODER/ODR GPIO, CR1/CNT timer */
static void gpio(void) { REG(GPIOA + 0x00) = (REG(GPIOA + 0x00) & ~(3u << 10)) | (1u << 10);   /* PA5 output */
                         REG(GPIOA + 0x14) = 1u << 5; RES[1] = REG(GPIOA + 0x14); RES[2] = REG(GPIOA + 0x10); RES[9] = 1u << 5; }
#else                      /* F1-style GPIO: CRL/ODR (CH32V, GD32V) */
#if defined(GPIOA)
static void gpio(void) { REG(GPIOA + 0x00) = (REG(GPIOA + 0x00) & ~(0xFu << 20)) | (0x3u << 20);  /* PA5 push-pull 50 MHz */
                         REG(GPIOA + 0x0C) = 1u << 5; RES[1] = REG(GPIOA + 0x0C); RES[2] = REG(GPIOA + 0x08); RES[9] = 1u << 5; }
#else
static void gpio(void) { RES[9] = 0xFFFFFFFF; }
#endif
#endif

#if defined(TIM)           /* STM32-style timer: PSC 0x28, ARR 0x2C, CR1 CEN, CNT 0x24 */
static void timer(void) { REG(TIM + 0x28) = 0; REG(TIM + 0x2C) = 0xFFFF; REG(TIM + 0x00) = 1;
                          RES[3] = REG(TIM + 0x24); delay(); RES[4] = REG(TIM + 0x24); }
#elif defined(CTIMER)      /* LPC CTIMER: TCR 0x04 CEN, TC 0x08 */
static void timer(void) { REG(CTIMER + 0x04) = 1; RES[3] = REG(CTIMER + 0x08); delay(); RES[4] = REG(CTIMER + 0x08); }
#elif defined(TIMG)        /* ESP32 TIMG T0: CONFIG 0x00 EN bit31 INCREASE bit30, LO 0x04, UPDATE 0x0C */
static void timer(void) { REG(TIMG + 0x00) = (1u << 31) | (1u << 30) | (2u << 13); REG(TIMG + 0x0C) = 1; RES[3] = REG(TIMG + 0x04);
                          delay(); REG(TIMG + 0x0C) = 1; RES[4] = REG(TIMG + 0x04); }
#else
static void timer(void) { RES[3] = RES[4] = 0xFFFFFFFF; }
#endif

#if defined(ADC_F0)        /* F0/G0/C0-style ADC: ISR 0x00 ADRDY0 EOC2, CR 0x08 ADEN0 ADSTART2, CHSELR 0x28, DR 0x40 */
static void adc(void) { int t; REG(ADC_F0 + 0x08) |= 1; for (t = 0; t < TIMEOUT && !(REG(ADC_F0) & 1); t++) { }
                        REG(ADC_F0 + 0x28) = 1; REG(ADC_F0 + 0x08) |= 4;
                        for (t = 0; t < TIMEOUT && !(REG(ADC_F0) & 4); t++) { } RES[5] = t < TIMEOUT; RES[6] = REG(ADC_F0 + 0x40); }
#elif defined(ADC_G4)      /* G4-style ADC: ISR 0x00, CR 0x08 ADEN0 ADSTART2 ADVREGEN28, SQR1 0x30, DR 0x40 */
static void adc(void) { int t; REG(ADC_G4 + 0x08) = 1u << 28; delay(); REG(ADC_G4 + 0x08) |= 1;
                        for (t = 0; t < TIMEOUT && !(REG(ADC_G4) & 1); t++) { }
                        REG(ADC_G4 + 0x30) = 1u << 6; REG(ADC_G4 + 0x08) |= 4;
                        for (t = 0; t < TIMEOUT && !(REG(ADC_G4) & 4); t++) { } RES[5] = t < TIMEOUT; RES[6] = REG(ADC_G4 + 0x40); }
#else
static void adc(void) { RES[5] = RES[6] = 0xFFFFFFFF; }
#endif

#if defined(USART_F1)      /* SR 0x00 TXE7, DR 0x04, CR1 0x0C UE13 TE3 */
static void uart_init(void) { REG(USART_F1 + 0x0C) = (1u << 13) | (1u << 3); }
static int uart_putc(char c) { int t; for (t = 0; t < TIMEOUT && !(REG(USART_F1) & 0x80); t++) { } REG(USART_F1 + 0x04) = c; return t < TIMEOUT; }
#elif defined(USART_F7)    /* CR1 0x00 UE0 TE3, ISR 0x1C TXE7, TDR 0x28 */
static void uart_init(void) { REG(USART_F7) = 1u | (1u << 3); }
static int uart_putc(char c) { int t; for (t = 0; t < TIMEOUT && !(REG(USART_F7 + 0x1C) & 0x80); t++) { } REG(USART_F7 + 0x28) = c; return t < TIMEOUT; }
#elif defined(PL011)       /* DR 0x00, FR 0x18 TXFF5, CR 0x30 UARTEN0 TXE8 */
static void uart_init(void) { REG(PL011 + 0x30) = 1u | (1u << 8); }
static int uart_putc(char c) { int t; for (t = 0; t < TIMEOUT && (REG(PL011 + 0x18) & 0x20); t++) { } REG(PL011) = c; return t < TIMEOUT; }
#elif defined(LPCUSART)    /* CFG 0x00 ENABLE0 DATALEN 8b (1<<2), STAT 0x08 TXRDY2, TXDAT 0x1C */
static void uart_init(void) { REG(LPCUSART) = 1u | (1u << 2); }
static int uart_putc(char c) { int t; for (t = 0; t < TIMEOUT && !(REG(LPCUSART + 0x08) & 4); t++) { } REG(LPCUSART + 0x1C) = c; return t < TIMEOUT; }
#elif defined(ESPUART)     /* FIFO 0x00, STATUS 0x1C TXFIFO_CNT bits 16..25 */
static void uart_init(void) { }
static int uart_putc(char c) { int t; for (t = 0; t < TIMEOUT && ((REG(ESPUART + 0x1C) >> 16) & 0x3FF) >= 120; t++) { } REG(ESPUART) = c; return t < TIMEOUT; }
#endif
static void uart_puts(const char *s) { int ok = 1; while (*s) ok &= uart_putc(*s++); RES[7] = ok; }

int main(void) {
    for (int i = 0; i < 12; i++) RES[i] = 0;
    gpio(); timer(); adc();
    uart_init(); uart_puts("HELLO " CHIP "\r\n");
    RES[0] = 0xC0DE;
    for (;;) { }
}

#if defined(__riscv)
__attribute__((naked, section(".start"))) void _start(void) {
    __asm__ volatile("la sp, __stack_top\n j main");
}
#else
extern uint32_t __stack_top;
__attribute__((section(".vectors"), used)) const void *vectors[] = { &__stack_top, (void *)main };
#endif
