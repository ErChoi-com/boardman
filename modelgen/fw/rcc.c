/* An STM32L1 clock setup as ST's HAL does it (HAL_RCC_OscConfig, HAL_RCC_ClockConfig): switch an oscillator on
   and wait for its ready flag, switch the system clock and wait for the switch status, each wait bounded as
   HAL's timeouts are. Written to RM0038 6.3: RCC at 0x40023800 (Table 5); RCC_CR 0x00: HSION bit 0, HSIRDY 1,
   MSIRDY 9, HSERDY 17, PLLON 24, PLLRDY 25 ("set by hardware"; reset value 0x0000 0300: MSI on and ready);
   RCC_CFGR 0x08: SW[1:0] bits 1:0, SWS[1:0] bits 3:2 ("set and cleared by hardware"), 01 = HSI; RCC_CSR 0x34:
   LSION bit 0, LSIRDY bit 1.
   Results at RAM_BASE + 0x100: [0] 0xD0D0 booted, then 1 for each step that behaved:
   [1] MSI ready at reset and SWS = MSI, [2] HSIRDY after HSION, [3] SWS = HSI after SW = HSI,
   [4] LSIRDY after LSION, [5] PLLRDY after PLLON, [6] PLLRDY clear after PLLON off,
   [7] HSERDY stays clear when firmware writes it (hardware's bit, HSE never switched on). */
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define OUT ((volatile uint32_t *)(RAM_BASE + 0x100u))
#define RCC 0x40023800u
#define CR (RCC + 0x00u)
#define CFGR (RCC + 0x08u)
#define CSR (RCC + 0x34u)
#define WAIT 100000                                      /* polls: well past any real start-up time */

extern uint32_t __stack_top;
void reset(void);
static void idle(void) { for (;;) {} }

__attribute__((section(".vectors"), used)) static void (*const vectors[16])(void) = {
    (void (*)(void))&__stack_top, reset, idle, idle, idle, idle, idle, 0, 0, 0, 0, idle, idle, 0, idle, idle,
};

static uint32_t until(uint32_t reg, uint32_t mask, uint32_t want)
{
    for (int i = 0; i < WAIT; i++)
        if ((R32(reg) & mask) == want) return 1;
    return 0;
}

void reset(void)
{
    OUT[0] = 0xD0D0;
    OUT[1] = (R32(CR) & (1u << 9)) && (R32(CFGR) & (3u << 2)) == 0;
    R32(CR) |= 1u << 0;                                  /* HSION */
    OUT[2] = until(CR, 1u << 1, 1u << 1);
    R32(CFGR) = (R32(CFGR) & ~3u) | 1u;                  /* SW = HSI */
    OUT[3] = until(CFGR, 3u << 2, 1u << 2);
    R32(CSR) |= 1u << 0;                                 /* LSION */
    OUT[4] = until(CSR, 1u << 1, 1u << 1);
    R32(CR) |= 1u << 24;                                 /* PLLON */
    OUT[5] = until(CR, 1u << 25, 1u << 25);
    R32(CR) &= ~(1u << 24);
    OUT[6] = until(CR, 1u << 25, 0);
    R32(CR) |= 1u << 17;                                 /* HSERDY: not the firmware's to set */
    OUT[7] = (R32(CR) & (1u << 17)) == 0;
    for (;;) __asm volatile ("wfi");
}
