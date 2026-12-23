/* Interrupt firmware for a generated STM32 model: a timer update interrupt, a received USART byte and a
   button on PA0 through EXTI, each counted by its handler. Written to the vendor's reference manual, not
   to Renode's models: a model that does not behave like the chip makes a count stay 0.

   Defines (irq_run.py passes them per chip; the IRQ numbers come from the vendor's SVD):
     TIM, TIM_IRQ          a general-purpose timer (CR1 0x00, DIER 0x0C, SR 0x10, PSC 0x28, ARR 0x2C)
     USART, USART_IRQ      a USART with ISR/RDR (CR1 0x00, ISR 0x1C, RDR 0x24; RXNEIE = CR1 bit 5);
                           USART_F4: the F1/F4 one (SR 0x00, DR 0x04, CR1 0x0C)
     EXTI, EXTI_IRQ        EXTI line 0's interrupt; EXTI1_IRQ line 1's (the same on a C0: EXTI0_1)
     GPIOA                 port A (MODER 0x00), for buttons on PA0 and PA1; port B at GPIOA + 0x400 (PB1)
     EXTI_F4 + SYSCFG      EXTI with IMR1 0x00, RTSR1 0x08, PR1 0x14; port select in SYSCFG_EXTICR1 (0x08)
     EXTI_G0               EXTI with RTSR1 0x00, RPR1 0x0C, EXTICR1 0x60, IMR1 0x80 (C0, G0, L5, U5, WBA)
     EXTI_H7 + SYSCFG      EXTI with RTSR1 0x00, CPUIMR1 0x80, CPUPR1 0x88 (RM0433 20.6); port select in
                           SYSCFG_EXTICR1 (0x08)
     RCC_* (optional)      clock enables, written as the chip needs them
   Results at RAM_BASE + 0x100: [0] done, [1] timer count, [2] usart count, [3] last byte, [4] EXTI line 0
   count, [5] EXTI line 1 count, [6] lines a rising edge left in FPR1 (G0/C0 style only; 0 on the chip),
  [7] EXTI line 2 count: line 2 (PA2) has a rising trigger but its mask bit clear, so it must stay 0 until a
  received 'B' unmasks it; a new PA2 edge must then count 1 (so the check cannot pass with no line 2 at all).
  Releasing PA0 is a falling edge with no falling trigger: line 0 must still count 1. */
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define OUT ((volatile uint32_t *)(RAM_BASE + 0x100u))
#define NVIC_ISER 0xE000E100u
#if defined(EXTI_H7)                          /* the F4-style registers' places on this chip */
#define EXTI_IMR 0x80u
#define EXTI_RTSR 0x00u
#define EXTI_PR 0x88u
#else
#define EXTI_IMR 0x00u
#define EXTI_RTSR 0x08u
#define EXTI_PR 0x14u
#endif

extern uint32_t __stack_top;
void reset(void);
static void idle(void) { for (;;) {} }

static void tim_isr(void) { R32(TIM + 0x10) = 0; OUT[1]++; }
#ifdef USART_F4                               /* F1/F4 USART: SR 0x00, DR 0x04, CR1 0x0C (UE bit 13) */
#define USART_RX (USART + 0x04)
#define USART_CR1 (USART + 0x0C)
#define USART_UE (1u << 13)
#else                                          /* F0/F7/G0/G4/C0 USART: CR1 0x00 (UE bit 0), RDR 0x24 */
#define USART_RX (USART + 0x24)
#define USART_CR1 (USART + 0x00)
#define USART_UE (1u << 0)
#endif
/* A received 'B' unmasks EXTI line 2: the positive control of the masked-line check (line 2 must then fire). */
static void usart_isr(void)
{
    OUT[3] = R32(USART_RX) & 0xFF;
    OUT[2]++;
    if (OUT[3] == 'B') {
        /* An edge sets the pending bit even while masked; clear it first, as firmware does, so only a new edge counts. */
#ifdef EXTI_G0
        R32(EXTI + 0x0C) = 4u;                /* RPR1: write 1 to clear */
        R32(EXTI + 0x80) |= 4u;               /* IMR1 */
#else
        R32(EXTI + EXTI_PR) = 4u;             /* PR: write 1 to clear */
        R32(EXTI + EXTI_IMR) |= 4u;           /* IMR */
#endif
    }
}
/* As ST's HAL_GPIO_EXTI_IRQHandler: on a G0/C0-style EXTI both RPR1 and FPR1 are looked at and cleared
   (a rising edge belongs in RPR1); OUT[6] keeps the lines found in FPR1, so a model that files a rising edge
   as a falling one shows. */
static void exti_isr(void)
{
#ifdef EXTI_G0
    uint32_t r = R32(EXTI + 0x0C) & 3u, f = R32(EXTI + 0x10) & 3u;   /* RPR1, FPR1: write 1 to clear */
    R32(EXTI + 0x0C) = r;
    R32(EXTI + 0x10) = f;
    OUT[6] |= f;
    uint32_t p = r | f;
#else
    uint32_t p = R32(EXTI + EXTI_PR) & 3u;                           /* PR1 */
    R32(EXTI + EXTI_PR) = p;
#endif
    if (p & 1u) OUT[4]++;
    if (p & 2u) OUT[5]++;
}

#ifndef N_IRQ
#define N_IRQ 96                               /* family_run passes the chip's: N6's USART1 is 159 */
#endif
/* line 2 is masked: on the chip this handler never runs (EXTI2, or EXTI2_3 on a C0) */
static void exti2_isr(void)
{
#ifdef EXTI_G0
    R32(EXTI + 0x0C) = 4u;
    R32(EXTI + 0x10) = 4u;
#else
    R32(EXTI + EXTI_PR) = 4u;
#endif
    OUT[7]++;
}

__attribute__((section(".vectors"), used)) static void (*const vectors[16 + N_IRQ])(void) = {
    (void (*)(void))&__stack_top, reset, idle, idle, idle, idle, idle, 0, 0, 0, 0, idle, idle, 0, idle, idle,
    [16 ... 16 + N_IRQ - 1] = idle,
    [16 + TIM_IRQ] = tim_isr,
    [16 + USART_IRQ] = usart_isr,
    [16 + EXTI_IRQ] = exti_isr,
    [16 + EXTI1_IRQ] = exti_isr,
    [16 + EXTI2_IRQ] = exti2_isr,
};

static void enable(int irq) { R32(NVIC_ISER + 4u * (irq / 32)) = 1u << (irq % 32); }

void reset(void)
{
    for (int i = 0; i < 8; i++) OUT[i] = 0;
#ifdef RCC_GPIOA
    R32(RCC_GPIOA) |= RCC_GPIOA_BIT;
#endif
#ifdef RCC_GPIOB
    R32(RCC_GPIOB) |= RCC_GPIOB_BIT;
#endif
#ifdef RCC_TIM
    R32(RCC_TIM) |= RCC_TIM_BIT;
#endif
#ifdef RCC_USART
    R32(RCC_USART) |= RCC_USART_BIT;
#endif
#ifdef RCC_SYSCFG
    R32(RCC_SYSCFG) |= RCC_SYSCFG_BIT;
#endif
    /* timer: update interrupt every 1000 ticks */
    R32(TIM + 0x28) = 0;                      /* PSC */
    R32(TIM + 0x2C) = 999;                    /* ARR */
    R32(TIM + 0x0C) = 1;                      /* DIER.UIE */
    R32(TIM + 0x00) = 1;                      /* CR1.CEN */
    /* USART: receive with RXNE interrupt */
    R32(USART_CR1) = USART_UE | (1u << 2) | (1u << 3) | (1u << 5);   /* UE, RE, TE, RXNEIE */
    /* PA0 as a digital input (MODER bits 1:0 = 00): G4 and C0 reset every pin to analog, which cuts the
       input off from EXTI on the real chip */
    R32(GPIOA + 0x00) &= ~0x3Fu;             /* PA0, PA1, PA2 */
    R32(GPIOA + 0x400 + 0x00) &= ~(3u << 2);  /* PB1 too (port B is port A + 0x400 on these chips) */
    /* EXTI line 0 from port A, line 1 from port B, rising edges: PA1 must not reach line 1 */
#ifdef EXTI_G0
    R32(EXTI + 0x60) = (R32(EXTI + 0x60) & ~0xFFFFu) | (1u << 8);   /* EXTICR1: EXTI0 = PA, EXTI1 = PB */
    R32(EXTI + 0x00) |= 7;                    /* RTSR1: lines 0-2 (line 2 from PA2: EXTICR's reset value) */
    R32(EXTI + 0x80) |= 3;                    /* IMR1: lines 0, 1 only */
#else
    R32(SYSCFG + 0x08) = (R32(SYSCFG + 0x08) & ~0xFFu) | (1u << 4); /* SYSCFG_EXTICR1: EXTI0 = PA, EXTI1 = PB */
    R32(EXTI + EXTI_RTSR) |= 7;               /* RTSR1: lines 0-2 */
    R32(EXTI + EXTI_IMR) |= 3;                /* IMR1: lines 0, 1 only */
#endif
    enable(TIM_IRQ);
    enable(USART_IRQ);
    enable(EXTI_IRQ);
    enable(EXTI1_IRQ);
    enable(EXTI2_IRQ);
    __asm volatile ("cpsie i");
    OUT[0] = 0xD0D0;
    for (;;) __asm volatile ("wfi");
}
