/* STM32F072: TIM1 at 25 % with both outputs of channel 1 on (PA8 CH1, PA7 CH1N) and only CH2N of channel 2 (PB0). The
   main output enable stays off until `go` is written from outside. Bare registers, no start-up files. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
volatile uint32_t go, seen;                 /* seen: BDTR as the firmware reads it back */
static void main_(void) {
    go = seen = 0;
    R(0x40021014) |= 3u << 17;                                  /* RCC_AHBENR: GPIOA, GPIOB */
    R(0x40021018) |= 1u << 11;                                  /* RCC_APB2ENR: TIM1 */
    R(0x48000020) = 2u << 28; R(0x48000024) = 2u;               /* PA7, PA8: AF2 */
    R(0x48000420) = 2u;                                         /* PB0: AF2 = TIM1_CH2N */
    R(0x48000000) = (R(0x48000000) & ~(15u << 14)) | 10u << 14; /* PA7, PA8 alternate */
    R(0x48000400) = (R(0x48000400) & ~3u) | 2u;
    R(0x40012C28) = 0; R(0x40012C2C) = 7999; R(0x40012C34) = 2000; R(0x40012C38) = 2000;
    R(0x40012C18) = 6u << 4 | 6u << 12;                         /* PWM mode 1 on both channels */
    R(0x40012C20) = 1u | 1u << 2 | 1u << 6;                     /* CC1E, CC1NE, CC2NE */
    R(0x40012C14) = 1; R(0x40012C00) = 1;
    while (!go) { }
    R(0x40012C44) |= 1u << 15;                                  /* BDTR: MOE */
    R(0x40012C44) |= 10u;                                       /* and dead time, read-modify-write: MOE has to be there */
    seen = R(0x40012C44);
    for (;;) { }
}
__attribute__((section(".vectors"), used)) void *const vectors[] = {(void *)0x20001000, (void *)main_};
