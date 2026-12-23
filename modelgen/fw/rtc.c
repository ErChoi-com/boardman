/* RTC alarm A through EXTI line 17, written to the reference manual (RM0090 26.6 and 12.2.5, RM0433 46.6 and
   20): the RTC_Alarm interrupt is "RTC Alarms (A and B) through EXTI line" (RM0090 Table 62). So:
   phase A: EXTI line 17 masked (IMR bit 17 clear). The alarm fires every second (all ALRMAR masks set); the
            firmware sees it by polling ALRAF and clears it. No interrupt may come.
   phase B: after two polled alarms, line 17 is unmasked (rising trigger set from the start). The next alarm
            must interrupt, with EXTI PR bit 17 set in the handler.
   Defines: RTC, EXTI, EXTI_H7 (CPUIMR1 0x80, RTSR1 0x00, CPUPR1 0x88; else IMR 0x00, RTSR 0x08, PR 0x14),
   ALARM_IRQ, RCC_PWREN/_BIT (optional), PWR_CR (DBP bit 8), RCC_BDCR (RTCEN bit 15, RTCSEL 9:8 = LSI),
   RCC_CSR (LSION bit 0).
   Results at RAM_BASE + 0x100: [0] 0xD0D0 booted, [1] alarms polled in phase A, [2] interrupts in phase A,
   [3] interrupts in phase B, [4] of those with EXTI PR17 set. */
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define OUT ((volatile uint32_t *)(RAM_BASE + 0x100u))
#define NVIC_ISER 0xE000E100u
#ifdef EXTI_H7
#define EXTI_IMR 0x80u
#define EXTI_RTSR 0x00u
#define EXTI_PR 0x88u
#else
#define EXTI_IMR 0x00u
#define EXTI_RTSR 0x08u
#define EXTI_PR 0x14u
#endif
#define RTC_CR (RTC + 0x08u)
#define RTC_ISR (RTC + 0x0Cu)
#define RTC_ALRMAR (RTC + 0x1Cu)
#define RTC_WPR (RTC + 0x24u)
#define ALRAF (1u << 8)
#define INIT (1u << 7)
#define LINE17 (1u << 17)
#ifndef N_IRQ
#define N_IRQ 150
#endif

extern uint32_t __stack_top;
void reset(void);
static void idle(void) { for (;;) {} }
static volatile uint32_t phase;

/* As ST's HAL: clear ALRAF (rc_w0) without touching INIT, then the EXTI line's pending bit (write 1). */
static void clear_alarm(void) { R32(RTC_ISR) = ~(ALRAF | INIT) | (R32(RTC_ISR) & INIT); }

static void alarm_isr(void)
{
    uint32_t pr = R32(EXTI + EXTI_PR) & LINE17;
    if (phase == 0) OUT[2]++;
    else { OUT[3]++; if (pr) OUT[4]++; }
    clear_alarm();
    R32(EXTI + EXTI_PR) = LINE17;
}

__attribute__((section(".vectors"), used)) static void (*const vectors[16 + N_IRQ])(void) = {
    (void (*)(void))&__stack_top, reset, idle, idle, idle, idle, idle, 0, 0, 0, 0, idle, idle, 0, idle, idle,
    [16 ... 16 + N_IRQ - 1] = idle,
    [16 + ALARM_IRQ] = alarm_isr,
};

void reset(void)
{
    for (int i = 0; i < 8; i++) OUT[i] = 0;
    phase = 0;
#ifdef RCC_PWREN
    R32(RCC_PWREN) |= RCC_PWREN_BIT;
#endif
    R32(PWR_CR) |= 1u << 8;                              /* DBP: backup domain writable */
    R32(RCC_CSR) |= 1u;                                  /* LSION */
    R32(RCC_BDCR) = (R32(RCC_BDCR) & ~(3u << 8)) | (2u << 8) | (1u << 15);   /* RTCSEL = LSI, RTCEN */
    R32(RTC_WPR) = 0xCA; R32(RTC_WPR) = 0x53;            /* unlock */
    /* calendar initialization, as HAL_RTC_Init (RM0090 26.3.7): INIT, wait INITF, prescalers, time, exit */
    R32(RTC_ISR) |= INIT;
    for (int i = 0; i < 100000 && !(R32(RTC_ISR) & (1u << 6)); i++) {}
    R32(RTC + 0x10u) = (127u << 16) | 249u;              /* PRER: 32 kHz LSI / 128 / 250 = 1 Hz */
    R32(RTC + 0x00u) = 0;                                /* TR: 00:00:00 */
    R32(RTC_ISR) &= ~INIT;
    R32(RTC_CR) &= ~(1u << 8);                           /* ALRAE off */
    for (int i = 0; i < 100000 && !(R32(RTC_ISR) & 1u); i++) {}   /* ALRAWF */
    R32(RTC_ALRMAR) = 0x80808080u;                       /* MSK1-4: every second */
    R32(RTC_CR) |= (1u << 12) | (1u << 8);               /* ALRAIE, ALRAE */
    R32(EXTI + EXTI_RTSR) |= LINE17;
    R32(EXTI + EXTI_IMR) &= ~LINE17;                     /* phase A: masked */
    R32(NVIC_ISER + 4u * (ALARM_IRQ / 32)) = 1u << (ALARM_IRQ % 32);
    __asm volatile ("cpsie i");
    OUT[0] = 0xD0D0;
    while (OUT[1] < 2) {                                 /* poll two alarms while the line is masked */
        if (R32(RTC_ISR) & ALRAF) { OUT[1]++; clear_alarm(); R32(EXTI + EXTI_PR) = LINE17; }
    }
    phase = 1;
    R32(EXTI + EXTI_IMR) |= LINE17;                      /* phase B */
    for (;;) __asm volatile ("wfi");
}
