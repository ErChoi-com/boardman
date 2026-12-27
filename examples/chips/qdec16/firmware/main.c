/* An STM32F072 with a QDEC16 on SPI1: prints the encoder's position each time the chip's interrupt says it moved.
 * PA4 CS, PA5 SCK, PA6 MISO, PA7 MOSI, PA3 IRQ_N (falling edge), PA9 USART1_TX. Register addresses: RM0091. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define R8(a) (*(volatile uint8_t *)(a))
#define GPIOA 0x48000000u
#define SPI1 0x40013000u
#define USART1 0x40013800u
#define EXTI 0x40010400u
#ifndef SPI_MODE
#define SPI_MODE 0u                                /* CPOL << 1 | CPHA: the chip has mode 0 */
#endif
enum { ID, CTRL, FILTER, STATUS, COUNT_L, COUNT_H, READ = 0x80 };
enum { ENABLE = 1, IRQ_MOVED = 0x10, IRQ_ERROR = 0x20, IRQ_WRAP = 0x40 };

static volatile int16_t position;
static volatile uint8_t flags;

static uint8_t spi(uint8_t out)
{
    while (!(R(SPI1 + 8) & 2)) { }                  /* TXE */
    R8(SPI1 + 0x0C) = out;
    while (!(R(SPI1 + 8) & 1)) { }                  /* RXNE */
    return R8(SPI1 + 0x0C);
}
static void select(int on) { R(GPIOA + 0x18) = on ? 1u << (16 + 4) : 1u << 4; }
static void put(uint8_t reg, uint8_t value) { select(1); spi(reg); spi(value); select(0); }
static uint8_t get(uint8_t reg) { select(1); spi(READ | reg); uint8_t v = spi(0); select(0); return v; }

void EXTI2_3_IRQHandler(void)
{
    R(EXTI + 0x14) = 1u << 3;
    do {                                            /* the edge comes once: go on until the chip lets go of the line */
        uint8_t status = get(STATUS);
        put(STATUS, status);                        /* first cleared, then read: a step in between sets the flag again */
        select(1);
        spi(READ | COUNT_L);
        uint8_t low = spi(0), high = spi(0);
        select(0);
        position = (int16_t)(high << 8 | low);
        flags |= status;
    } while (!(R(GPIOA + 0x10) & 1u << 3));
}

static void putc_(char c) { while (!(R(USART1 + 0x1C) & (1u << 7))) { } R(USART1 + 0x28) = (uint8_t)c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void number(int32_t v)
{
    char b[11];
    int n = 0;
    uint32_t u = v < 0 ? (uint32_t)-v : (uint32_t)v;
    if (v < 0) putc_('-');
    do { b[n++] = (char)('0' + u % 10); u /= 10; } while (u);
    while (n) putc_(b[--n]);
}

int main(void)
{
    R(0x40021014) |= 1u << 17;                      /* GPIOA clock */
    R(0x40021018) |= (1u << 12) | (1u << 14);       /* SPI1, USART1 clocks */
    R(GPIOA + 0x18) = 1u << 4;                      /* CS high before it is an output */
    R(GPIOA) = (R(GPIOA) & ~0x000CFFC0u) | 1u << 8 | 2u << 10 | 2u << 12 | 2u << 14 | 2u << 18;
    R(GPIOA + 0x24) |= 1u << 4;                     /* PA9 AF1 */
    R(USART1 + 0x0C) = 69; R(USART1) = 1u << 3 | 1u;
    R(SPI1 + 4) = 7u << 8 | 1u << 12;               /* 8 bits, RXNE at 8 bits */
    R(SPI1) = 1u << 2 | 1u << 9 | 1u << 8 | 2u << 3 | SPI_MODE | 1u << 6;   /* master, /8, on */
    uint8_t id = get(ID);
    puts_("id "); number(id); puts_(id == 0x51 ? " ok\n" : " wrong\n");
    put(FILTER, 11);                                /* 12 clocks of 12 MHz: 1 us */
    put(CTRL, ENABLE | IRQ_MOVED | IRQ_ERROR);
    R(EXTI) |= 1u << 3; R(EXTI + 0x0C) |= 1u << 3;  /* line 3, falling edge */
    R(0xE000E100) = 1u << 6;                        /* EXTI2_3 */
    for (int32_t shown = 0;;) {
        int32_t now = position;
        if (now == shown) continue;
        shown = now;
        puts_("position "); number(now); puts_(flags & 2 ? " error\n" : "\n");
    }
}
extern uint32_t _estack, _sbss, _ebss;
void Reset_Handler(void) { for (uint32_t *p = &_sbss; p < &_ebss; p++) *p = 0; main(); for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[48] = {
    &_estack, Reset_Handler, [16 + 6] = EXTI2_3_IRQHandler };
