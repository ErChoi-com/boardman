/* STM32F072: turns an encoder on PB0 / PB1 itself, 1000 steps as fast as the core goes, then 1000 with the count read after every
 * tenth, and leaves what the QDEC16 on SPI1 (CS PA4) says in result: count and status << 16 after each, 1 when done. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define R8(a) (*(volatile uint8_t *)(a))
#define GPIOA 0x48000000u
#define GPIOB 0x48000400u
#define SPI1 0x40013000u
volatile uint32_t result[4];
static uint8_t spi(uint8_t o) { while (!(R(SPI1 + 8) & 2)) { } R8(SPI1 + 0x0C) = o; while (!(R(SPI1 + 8) & 1)) { } return R8(SPI1 + 0x0C); }
static void cs(int on) { R(GPIOA + 0x18) = on ? 1u << 20 : 1u << 4; }
static uint32_t count(void) { cs(1); spi(0x83); uint32_t s = spi(0); uint32_t c = spi(0); c |= (uint32_t)spi(0) << 8; cs(0); return c | s << 16; }
int main(void)
{
    static const uint32_t phase[4] = {3u << 16, 1u | 2u << 16, 3u, 2u | 1u << 16};
    R(0x40021014) |= 3u << 17; R(0x40021018) |= 1u << 12;
    R(GPIOA + 0x18) = 1u << 4;
    R(GPIOA) = (R(GPIOA) & ~0xFF00u) | 1u << 8 | 2u << 10 | 2u << 12 | 2u << 14;
    R(GPIOB) = (R(GPIOB) & ~0xFu) | 5u;
    R(SPI1 + 4) = 7u << 8 | 1u << 12; R(SPI1) = 1u << 2 | 1u << 9 | 1u << 8 | 2u << 3 | 1u << 6;
    cs(1); spi(1); spi(1); cs(0);
    for (uint32_t i = 1; i <= 1000; i++) R(GPIOB + 0x18) = phase[i & 3];        /* as fast as the core goes */
    result[0] = count();
    for (uint32_t i = 1; i <= 1000; i++) { R(GPIOB + 0x18) = phase[i & 3]; if (!(i % 10)) result[3] = count(); }   /* and with reads between */
    result[1] = count();
    result[2] = 1;
    for (;;) { }
}
extern uint32_t _estack;
void Reset_Handler(void) { main(); for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[2] = { &_estack, Reset_Handler };
