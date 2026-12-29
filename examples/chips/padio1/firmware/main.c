/* An STM32F072 with a PADIO1 on SPI1. Each encoder turns a servo, 5 steps of width for each click; a button puts servo 0 or 1 back to its middle.
 * It prints every event with what it did. PA4 CS, PA5 SCK, PA6 MISO, PA7 MOSI, PA3 the chip's QUEUE_IRQ_N, PA9 USART1_TX.
 * Register addresses: RM0091. */
#include "../padio1.h"
#define R(a) (*(volatile uint32_t *)(a))
#define R8(a) (*(volatile uint8_t *)(a))
#define GPIOA 0x48000000u
#define SPI1 0x40013000u
#define USART1 0x40013800u
#define SYSTICK 0xE000E010u

void padio1_transfer(uint8_t *bytes, int n)
{
    R(GPIOA + 0x18) = 1u << (16 + 4);
    for (int i = 0; i < n; i++) {
        while (!(R(SPI1 + 8) & 2)) { }              /* TXE */
        R8(SPI1 + 0x0C) = bytes[i];
        while (!(R(SPI1 + 8) & 1)) { }              /* RXNE */
        bytes[i] = R8(SPI1 + 0x0C);
    }
    R(GPIOA + 0x18) = 1u << 4;
}

static void putc_(char c) { while (!(R(USART1 + 0x1C) & (1u << 7))) { } R(USART1 + 0x28) = (uint8_t)c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void number(uint32_t u)
{
    char b[10];
    int n = 0;
    do { b[n++] = (char)('0' + u % 10); u /= 10; } while (u);
    while (n) putc_(b[--n]);
}

static uint8_t width[2] = {125, 125};               /* 1.5 ms: the middle */

static void to(int servo, int w)
{
    width[servo] = (uint8_t)(w < 0 ? 0 : w > 250 ? 250 : w);
    padio1_set_servo_width(servo, width[servo]);
    puts_("servo "); number((uint32_t)servo); puts_(" at "); number(500u + 8u * width[servo]); puts_(" us\n");
}

static void happened(uint8_t event)
{
    if (event >= PADIO1_BUTTONS0_ON && event <= PADIO1_BUTTONS7_ON) {
        int i = event - PADIO1_BUTTONS0_ON;
        puts_("button "); number((uint32_t)i); putc_('\n');
        if (i < 2) to(i, 125);
    } else switch (event) {
        case PADIO1_LEFT_UP: to(0, width[0] + 5); break;
        case PADIO1_LEFT_DOWN: to(0, width[0] - 5); break;
        case PADIO1_RIGHT_UP: to(1, width[1] + 5); break;
        case PADIO1_RIGHT_DOWN: to(1, width[1] - 5); break;
        default: break;
    }
}

static volatile uint8_t due;
void SysTick_Handler(void) { due = 1; }

/* A word to the chip, so that it knows we are there. After a silence, or a reset of the chip, everything is set anew. */
static void alive(void)
{
    if (!padio1_guard_was_silent()) return;
    to(0, width[0]);
    to(1, width[1]);
    padio1_set_servo_on(3);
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
    R(SPI1) = 1u << 2 | 1u << 9 | 1u << 8 | 2u << 3 | 1u << 6;     /* master, mode 0, 8 MHz / 8, on */
    R(SYSTICK + 4) = 800000 - 1; R(SYSTICK + 8) = 0; R(SYSTICK) = 7;    /* every 100 ms of 8 MHz */
    puts_(padio1_number() == PADIO1_NUMBER ? "padio1 ok\n" : "padio1 wrong\n");
    alive();
    for (;;) {
        if (!(R(GPIOA + 0x10) & 1u << 3)) happened(padio1_queue_next());
        else if (due) { due = 0; alive(); }
    }
}
extern uint32_t _estack, _sbss, _ebss, _sdata, _edata, _sidata;
void Reset_Handler(void)
{
    for (uint32_t *p = &_sdata, *q = &_sidata; p < &_edata;) *p++ = *q++;
    for (uint32_t *p = &_sbss; p < &_ebss; p++) *p = 0;
    main();
    for (;;) { }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[48] = { &_estack, Reset_Handler, [15] = SysTick_Handler };
