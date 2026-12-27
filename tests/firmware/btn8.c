/* STM32F072 with a BTN8 on SPI1 in mode 3 (PA4 CS, PA5 SCK, PA6 MISO, PA7 MOSI, PA3 IRQ_N) and a PASS1 (PB0 to its IN, its
 * OUT to PB1): prints the buttons each time IRQ_N is low, and at the start what PASS1 gives for 0, 1, 0. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define R8(a) (*(volatile uint8_t *)(a))
#define GPIOA 0x48000000u
#define GPIOB 0x48000400u
#define SPI1 0x40013000u
static void put(char c) { while (!(R(0x4001381C) & (1u << 7))) { } R(0x40013828) = (uint8_t)c; }
static uint8_t spi(uint8_t o) { while (!(R(SPI1 + 8) & 2)) { } R8(SPI1 + 0x0C) = o; while (!(R(SPI1 + 8) & 1)) { } return R8(SPI1 + 0x0C); }
int main(void)
{
    R(0x40021014) |= 3u << 17; R(0x40021018) |= 1u << 12 | 1u << 14;
    R(GPIOA + 0x18) = 1u << 4;
    R(GPIOA) = (R(GPIOA) & ~0x000CFFC0u) | 1u << 8 | 2u << 10 | 2u << 12 | 2u << 14 | 2u << 18;
    R(GPIOA + 0x24) |= 1u << 4;
    R(GPIOB) = (R(GPIOB) & ~0xFu) | 1u;
    R(0x4001380C) = 69; R(0x40013800) = 1u << 3 | 1u;
    R(SPI1 + 4) = 7u << 8 | 1u << 12; R(SPI1) = 3u | 1u << 2 | 1u << 9 | 1u << 8 | 5u << 3 | 1u << 6;
    for (uint32_t i = 0; i < 3; i++) {
        R(GPIOB + 0x18) = i == 1 ? 1u : 1u << 16;
        for (volatile int t = 0; t < 1000; t++) { }
        put(R(GPIOB + 0x10) & 2 ? '1' : '0');
    }
    put('\n');
    for (;;) {
        if (R(GPIOA + 0x10) & 1u << 3) continue;
        R(GPIOA + 0x18) = 1u << 20;
        uint8_t v = spi(0);
        R(GPIOA + 0x18) = 1u << 4;
        put("0123456789ABCDEF"[v >> 4]); put("0123456789ABCDEF"[v & 15]); put('\n');
    }
}
extern uint32_t _estack;
void Reset_Handler(void) { main(); for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[2] = { &_estack, Reset_Handler };
