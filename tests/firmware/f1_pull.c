/* STM32F103, no start-up code: PA4 an input with its pull-up, PA3 one with its pull-down, each edge of either counted by an
 * interrupt. `level` is both as read, PA4 in bit 0. Bit 2: PA5, given its high level while still an input, then made an
 * output. Bit 3: PA0, an input with its pull-up. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
volatile uint32_t falls, rises, level;
static void edge(void) {
    uint32_t line = R(0x40010414) & 0x18;
    R(0x40010414) = line;
    if (R(0x40010808) & line) rises++; else falls++;
}
int main(void) {
    falls = rises = 0;
    R(0x40021018) |= 1u | 1u << 2;                      /* AFIO, port A */
    R(0x4001080C) = 1u << 3;
    R(0x40010810) = 1u << 4 | 1u << (16 + 3) | 1u << 5;
    R(0x4001080C) |= 1u;                                /* ODR picks up for PA4 and PA0, down for PA3 */
    R(0x40010800) = (R(0x40010800) & ~0xFFF00Fu) | 0x388008u;
    R(0x40010414) = 0x18; R(0x4001040C) = 0x18; R(0x40010408) = 0x18; R(0x40010400) = 0x18;
    R(0xE000E100) = 1u << 10 | 1u << 9;                 /* EXTI4, EXTI3 */
    for (;;) level = (R(0x40010808) >> 4 & 1) | (R(0x40010808) >> 2 & 2) | (R(0x40010808) >> 3 & 4) | (R(0x40010808) << 3 & 8);
}
__attribute__((section(".vectors"), used)) void *const vectors[32] = {(void *)0x20001000, (void *)main,
    [16 + 9] = (void *)edge, [16 + 10] = (void *)edge};
