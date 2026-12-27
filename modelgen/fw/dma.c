/* DMA firmware for a generated STM32 model: USART1 receives four bytes by DMA into RAM, with the DMA's
   transfer-complete interrupt. Written to the vendor's reference manual (dma_run.py cites the pages per chip),
   not to Renode's models: a request wired to the wrong DMA, channel, stream or DMAMUX request number leaves
   the buffer empty and the interrupt silent.

   Defines (dma_run.py passes them per chip):
     USART                 USART1's base; USART_F4: the F1/F4 layout (DR 0x04, CR1 0x0C UE bit 13, CR3 0x14),
                           else the newer one (CR1 0x00 UE bit 0, CR3 0x08, RDR 0x24). RE is CR1 bit 2 and
                           DMAR CR3 bit 6 in both.
     DMA, DMA_IRQ          the DMA controller and the interrupt of the channel or stream used
     STREAM=s, CHSEL=c     a stream DMA (F2/F4/F7): SxCR at 0x10 + 0x18*s (CHSEL bits 27:25, MINC 10, TCIE 4,
                           EN 0), NDTR +4, PAR +8, M0AR +0xC; TCIF flag TC_BIT of the (L|H)ISR at FLAGS, cleared
                           through the (L|H)IFCR at FLAGS + 8
     CHANNEL=x             a channel DMA (F0/F1/L0/G0/G4/C0): CCRx at 0x08 + 0x14*(x-1) (MINC 7, TCIE 1, EN 0),
                           CNDTR +4, CPAR +8, CMAR +0xC; TCIFx is ISR bit 4*(x-1)+1, cleared in IFCR (0x04)
     CSELR=v               L0/L4 style request select: DMA_CSELR (0xA8) gets v in channel x's nibble
     DMAMUX, MUX_SLOT, MUX_REQ   DMAMUX_CxCR (DMAMUX + 4*slot) gets the request number in DMAREQ_ID
     RCC_EN1/RCC_EN1_BIT, RCC_EN2/RCC_EN2_BIT, RCC_EN3/RCC_EN3_BIT   clock enables, set before use
   Results at RAM_BASE + 0x100: [0] 0xD0D0 once set up, [1] transfer-complete interrupts, [2] the count register
   read in the interrupt, [3] the flag register read in the interrupt. The buffer is at RAM_BASE + 0x200. */
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define OUT ((volatile uint32_t *)(RAM_BASE + 0x100u))
#define BUF (RAM_BASE + 0x200u)
#define NVIC_ISER 0xE000E100u
#define N 4u

extern uint32_t __stack_top;
void reset(void);
static void idle(void) { for (;;) {} }

#ifdef USART_F4
#define USART_RX (USART + 0x04)
#define USART_CR1 (USART + 0x0C)
#define USART_CR3 (USART + 0x14)
#define USART_UE (1u << 13)
#else
#define USART_RX (USART + 0x24)
#define USART_CR1 (USART + 0x00)
#define USART_CR3 (USART + 0x08)
#define USART_UE (1u << 0)
#endif

#ifdef STREAM
#define CR (DMA + 0x10 + 0x18 * STREAM)
#define CNT (CR + 0x04)
#define FLAG_CLEAR (DMA + FLAGS + 0x08)
#define FLAG_READ (DMA + FLAGS)
#else
#define CR (DMA + 0x08 + 0x14 * (CHANNEL - 1))
#define CNT (CR + 0x04)
#define TC_BIT (4 * (CHANNEL - 1) + 1)
#define FLAG_CLEAR (DMA + 0x04)
#define FLAG_READ (DMA + 0x00)
#endif

static void dma_isr(void)
{
    uint32_t f = R32(FLAG_READ);
    if (f & (1u << TC_BIT)) {
        OUT[1]++;
        OUT[2] = R32(CNT);
        OUT[3] = f;
        R32(FLAG_CLEAR) = 1u << TC_BIT;
    }
}

__attribute__((section(".vectors"), used))
static void (*const vectors[16 + DMA_IRQ + 1])(void) = {
    [0] = (void (*)(void))&__stack_top, [1] = reset,
    [2 ... 15] = idle,
    [16 ... 16 + DMA_IRQ - 1] = idle,
    [16 + DMA_IRQ] = dma_isr,
};

__attribute__((section(".start"), used))
void reset(void)
{
    for (unsigned i = 0; i < 8; i++)
        OUT[i] = 0;
    for (unsigned i = 0; i < N; i++)
        ((volatile uint8_t *)BUF)[i] = 0;
#ifdef RCC_EN1
    R32(RCC_EN1) |= RCC_EN1_BIT;
#endif
#ifdef RCC_EN2
    R32(RCC_EN2) |= RCC_EN2_BIT;
#endif
#ifdef RCC_EN3
    R32(RCC_EN3) |= RCC_EN3_BIT;
#endif
#ifdef DMAMUX
    R32(DMAMUX + 4 * MUX_SLOT) = MUX_REQ;
#endif
#ifdef CSELR
    R32(DMA + 0xA8) = (uint32_t)CSELR << (4 * (CHANNEL - 1));
#endif
    R32(CR) = 0;
    R32(CR + 0x08) = USART_RX;                        /* peripheral address */
    R32(CR + 0x0C) = BUF;                             /* memory address */
    R32(CNT) = N;
#ifdef STREAM
    R32(CR) = ((uint32_t)CHSEL << 25) | (1u << 10) | (1u << 4);   /* peripheral to memory, MINC, TCIE */
    R32(CR) |= 1u;
#else
    R32(CR) = (1u << 7) | (1u << 1);                  /* read from peripheral, MINC, TCIE */
    R32(CR) |= 1u;
#endif
    R32(NVIC_ISER + 4 * (DMA_IRQ / 32)) = 1u << (DMA_IRQ % 32);
    R32(USART_CR3) |= 1u << 6;                        /* DMAR */
    R32(USART_CR1) |= USART_UE | (1u << 2);           /* UE, RE */
    OUT[0] = 0xD0D0;
    for (;;)
        __asm__ volatile("wfi");
}
