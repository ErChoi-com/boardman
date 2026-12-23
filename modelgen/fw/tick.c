/* SysTick at the reset core clock, as ST's HAL sets it up (HAL_InitTick: LOAD = SystemCoreClock / 1000 - 1,
   CLKSOURCE = processor clock, TICKINT, ENABLE; SystemCoreClock is the reset clock until SystemClock_Config
   changes it). The Cortex-M SysTick counts the processor clock (ARMv7-M ARM B3.3; ARMv6-M ARM B3.3), so one
   interrupt per millisecond of the chip's own time when the clock is the manual's reset clock.
   CLK_HZ: the reset clock, from the chip's reference manual (cited in tick_run.py).
   Optional SWITCH: at the 100th tick the firmware changes the core clock as the manual describes (one
   register field: SW_REG, SW_MASK, SW_VAL) and reloads LOAD for CLK2_HZ, as HAL_RCC_ClockConfig does
   (it calls HAL_InitTick with the new SystemCoreClock). Ticks after the change count in [2].
   Results at RAM_BASE + 0x100: [0] 0xD0D0 booted, [1] ticks before the change (all of them without SWITCH),
   [2] ticks after it. */
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define OUT ((volatile uint32_t *)(RAM_BASE + 0x100u))
#define SYST_CSR 0xE000E010u
#define SYST_RVR 0xE000E014u
#define SYST_CVR 0xE000E018u

extern uint32_t __stack_top;
void reset(void);
static void idle(void) { for (;;) {} }
static volatile uint32_t phase;

static void start(uint32_t hz)
{
    R32(SYST_CSR) = 0;
    R32(SYST_RVR) = hz / 1000u - 1u;
    R32(SYST_CVR) = 0;
    R32(SYST_CSR) = 7u;                                  /* CLKSOURCE = processor clock, TICKINT, ENABLE */
}

static void tick_isr(void)
{
    if (phase == 0) OUT[1]++;
    else OUT[2]++;
}

__attribute__((section(".vectors"), used)) static void (*const vectors[16])(void) = {
    (void (*)(void))&__stack_top, reset, idle, idle, idle, idle, idle, 0, 0, 0, 0, idle, idle, 0, idle, tick_isr,
};

void reset(void)
{
    OUT[0] = 0xD0D0;
    start(CLK_HZ);
#ifdef SW_REG
    while (OUT[1] < 100) __asm volatile ("wfi");
    R32(SW_REG) = (R32(SW_REG) & ~(uint32_t)SW_MASK) | SW_VAL;
    phase = 1;
    start(CLK2_HZ);
#endif
    for (;;) __asm volatile ("wfi");
}
