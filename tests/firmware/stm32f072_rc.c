/* STM32F072 on its 8 MHz HSI: TIM3_CH1 on PA6 at 1 kHz, 35 % high, and ADC_IN0 (PA0) read without end.
   Bare registers, no start-up files: nothing here needs .data, and .bss is cleared by hand. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
volatile uint32_t adc[2];                   /* sum and count of the readings, read from outside */
static void main_(void) {
    adc[0] = adc[1] = 0;
    R(0x40021014) |= 1u << 17;                                  /* RCC_AHBENR: GPIOA */
    R(0x40021018) |= 1u << 9;                                   /* RCC_APB2ENR: ADC */
    R(0x4002101C) |= 1u << 1;                                   /* RCC_APB1ENR: TIM3 */
    R(0x48000020) = (R(0x48000020) & ~(15u << 24)) | 1u << 24;  /* PA6: AF1 = TIM3_CH1 */
    R(0x48000000) = (R(0x48000000) & ~(3u << 12 | 3u)) | 2u << 12 | 3u;     /* PA6 AF, PA0 analog */
    R(0x40000428) = 0; R(0x4000042C) = 7999; R(0x40000434) = 2800;          /* PSC, ARR, CCR1 */
    R(0x40000418) = 6u << 4 | 1u << 3; R(0x40000420) = 1; R(0x40000414) = 1; R(0x40000400) = 1;
    R(0xE000E014) = 7999; R(0xE000E018) = 0; R(0xE000E010) = 5; /* SysTick: 1 ms, polled */
    R(0x40012428) = 1; R(0x40012408) = 1;                       /* CHSELR: channel 0; ADEN */
    while (!(R(0x40012400) & 1)) { }
    for (;;) {
        R(0x40012408) |= 4;                                     /* ADSTART */
        while (!(R(0x40012400) & 4)) { }
        adc[0] += R(0x40012440); adc[1]++;
    }
}
__attribute__((section(".vectors"), used)) void *const vectors[] = {(void *)0x20001000, (void *)main_};
