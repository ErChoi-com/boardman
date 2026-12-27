/* ADC expected-behaviour firmware for STM32L151 (RM0038 Rev 18), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF+ = 3.3 V): ADC_IN1 0.5, ADC_IN3 1.5, ADC_IN5 2.5.
   Pins (RM0038 Table 41 p.196-197, I/O groups): ADC_IN1 = PA1, ADC_IN3 = PA3, ADC_IN5 = PA5.
   The L1 ADC has no calibration (no test b) and no ready flag other than ADONS. */
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define OUT ((volatile uint32_t *)(RAM_BASE + 0x100u))
#define BUF ((volatile uint32_t *)(RAM_BASE + 0x800u))
#define TIMEOUT 3000000u
#define ABSENT 300000u
#define DONE_MAGIC 0xADC0D0D0u

/* BEGIN WORDS (must match <chip>.expected.json: word index = #define) */
#define W_DONE 0
#define W_ERR_FIRST 1
#define W_ERR_COUNT 2
#define W_ERR_LAST 3
#define W_A_CR2_RESET 4
#define W_A_SR_RESET 5
#define W_A_CR2_ON 6
#define W_C_ADONS 7
#define W_C_RCNR 8
#define W_D_EOC 9
#define W_D_STRT 10
#define W_D_SWSTART_AFTER 11
#define W_D_DATA_CH5 12
#define W_D_EOC_AFTER_READ 13
#define W_E_DATA0_CH5 14
#define W_E_EOC0_AFTER_READ 15
#define W_E_DATA1_CH1 16
#define W_E_EOC1_AFTER_READ 17
#define W_E_DATA2_CH3 18
#define W_E_EOC2_AFTER_READ 19
#define W_E_OVR 20
#define W_E_EOC_AFTER_W0 21
#define W_E_DATA_AFTER_W0_CH1 22
#define W_F_TCIF1 23
#define W_F_CNDTR 24
#define W_F_BUF0_CH5 25
#define W_F_BUF1_CH1 26
#define W_F_BUF2_CH3 27
#define W_F_OVR 28
#define W_F_CR2_DMA_AFTER 29
#define W_G_OVR 30
#define W_G_EOC 31
#define W_G_DR 32
#define W_G_RCNR_WHILE_OVR 33
#define W_G_EOC_SWSTART_WHILE_OVR 34
#define W_G_OVR_AFTER_W0 35
#define W_G_RECOVER_DATA_CH3 36
#define W_H_EOC_AFTER_SQR_STOP 37
#define W_H_ADONS_AFTER_OFF 38
#define W_H_CR2_AFTER_OFF 39
#define W_I_FREEZE_STRT_UNREAD 40
#define W_I_FREEZE_OVR 41
#define W_I_FREEZE_DATA_CH3 42
#define W_I_FREEZE_STRT_AFTER_READ 43
#define W_I_FREEZE_STRT_AFTER_EOC_W0 44
#define W_I_RES8_LEFT_CH3 45
#define W_I_RES6_LEFT_CH5 46
#define W_I_LEFT12_CH3 47
#define W_I_PDI_ADONS 48
#define W_I_PDI_DATA_CH5 49
#define N_WORDS 50
/* END WORDS */

/* Addresses: RM0038 Table 5 (register boundary addresses) p.47-48; offsets from each register's section. */
#define RCC          0x40023800u
#define RCC_CR       (RCC + 0x00u)
#define RCC_AHBENR   (RCC + 0x1Cu)
#define RCC_APB2ENR  (RCC + 0x20u)
#define GPIOA_MODER  0x40020000u
#define ADC          0x40012400u
#define ADC_SR       (ADC + 0x00u)
#define ADC_CR1      (ADC + 0x04u)
#define ADC_CR2      (ADC + 0x08u)
#define ADC_SMPR3    (ADC + 0x14u)
#define ADC_SQR1     (ADC + 0x30u)
#define ADC_SQR5     (ADC + 0x40u)
#define ADC_DR       (ADC + 0x58u)
#define ADC_CCR      (ADC + 0x300u + 0x04u)
#define DMA1         0x40026000u
#define DMA_ISR      (DMA1 + 0x00u)
#define DMA_IFCR     (DMA1 + 0x04u)
#define DMA_CCR1     (DMA1 + 0x08u)
#define DMA_CNDTR1   (DMA1 + 0x0Cu)
#define DMA_CPAR1    (DMA1 + 0x10u)
#define DMA_CMAR1    (DMA1 + 0x14u)

#define SR_EOC    (1u << 1)
#define SR_STRT   (1u << 4)
#define SR_OVR    (1u << 5)
#define SR_ADONS  (1u << 6)
#define SR_RCNR   (1u << 8)
#define SR_RCW0   0x3Fu              /* rc_w0 flags AWD..OVR: write 0 clears, 1 leaves unchanged */
#define CR1_SCAN  (1u << 8)
#define CR1_PDI   (1u << 17)
#define CR1_RES(r) ((uint32_t)(r) << 24)
#define CR2_ADON  (1u << 0)
#define CR2_CONT  (1u << 1)
#define CR2_DELS(d) ((uint32_t)(d) << 4)
#define CR2_DMA   (1u << 8)
#define CR2_EOCS  (1u << 10)
#define CR2_ALIGN (1u << 11)
#define CR2_SWSTART (1u << 30)
#define DELS_BASE CR2_DELS(3u)       /* 15 APB cycles after each conversion (note 3 p.296: fAPB ~2.1 MHz < fADCCLK = 4 MHz) */

extern uint32_t __stack_top;
void reset(void);
static void idle(void) { for (;;) {} }
__attribute__((section(".vectors"), used)) static void (*const vectors[16])(void) = {
    (void (*)(void))&__stack_top, reset, idle, idle, idle, idle, idle, 0, 0, 0, 0, idle, idle, 0, idle, idle,
};

static void fail(uint32_t code)
{
    if (OUT[W_ERR_FIRST] == 0) OUT[W_ERR_FIRST] = code;
    OUT[W_ERR_COUNT]++;
    OUT[W_ERR_LAST] = code;
}
static int wait_set(uint32_t a, uint32_t m, uint32_t code)
{
    for (uint32_t n = 0; n < TIMEOUT; n++) if (R32(a) & m) return 1;
    fail(code);
    return 0;
}
static int wait_clr(uint32_t a, uint32_t m, uint32_t code)
{
    for (uint32_t n = 0; n < TIMEOUT; n++) if (!(R32(a) & m)) return 1;
    fail(code);
    return 0;
}
static uint32_t appears(uint32_t a, uint32_t m)
{
    for (uint32_t n = 0; n < ABSENT; n++) if (R32(a) & m) return 1;
    return 0;
}
/* clear the rc_w0 flags in m (write 0 to them, 1 to the others) */
static void sr_clr(uint32_t m)
{
    R32(ADC_SR) = SR_RCW0 & ~m;                          /* S: ADC_SR flags rc_w0 (cleared by writing 0); §12.15.1 p.289-290 */
}
/* power on: ADON set only when ADONS = 0, then wait ADONS (§12.3.1 p.269) */
static void on(uint32_t code)
{
    R32(ADC_CR2) |= CR2_ADON;                            /* S: ADON = 1 with ADONS = 0; §12.3.1 p.269, §12.15.3 p.296 */
    wait_set(ADC_SR, SR_ADONS, code);
}
/* power off: ADON cleared only when ADONS = 1, then wait ADONS = 0 */
static void off(uint32_t code)
{
    R32(ADC_CR2) &= ~CR2_ADON;                           /* S: ADON = 0 with ADONS = 1; §12.3.1 p.269, §12.15.3 p.296 */
    wait_clr(ADC_SR, SR_ADONS, code);
}
/* regular sequence: L = n - 1, SQ1..SQ3; then wait RCNR = 0 (§12.7.2 p.279 steps 2-3) */
static void seq(uint32_t l, uint32_t a, uint32_t b, uint32_t c, uint32_t code)
{
    R32(ADC_SQR1) = l << 20;                             /* S: SQR1.L[4:0]; §12.15.10 p.301 */
    R32(ADC_SQR5) = a | (b << 5) | (c << 10);            /* S: SQR5.SQ1..SQ3; §12.15.14 p.303 */
    wait_clr(ADC_SR, SR_RCNR, code);
}
static void start(void)
{
    sr_clr(SR_RCW0);
    R32(ADC_CR2) |= CR2_SWSTART;                         /* S: SWSTART, only with ADONS = 1 and RCNR = 0; §12.15.3 p.294 */
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* clocks: MSI is SYSCLK after reset (§6.2.3 p.132); the ADC clock is always HSI (§12.3.2 p.269), here HSI/4 = 4 MHz */
    R32(RCC_CR) |= (1u << 0);                            /* S: HSION; §6.3.1 p.139-140 */
    wait_set(RCC_CR, 1u << 1, 0xE101);                   /* HSIRDY */
    R32(RCC_AHBENR) |= (1u << 0) | (1u << 24);           /* S: GPIOAEN, DMA1EN; §6.3.8 p.153-154 */
    R32(RCC_APB2ENR) |= (1u << 9);                       /* S: ADC1EN; §6.3.9 p.155 */
    R32(GPIOA_MODER) |= (3u << 2) | (3u << 6) | (3u << 10); /* S: PA1, PA3, PA5 analog (11); §7.4.1 p.183, §7.3.12 p.181 (RI_ASCR left at reset 0, §8.3.1 p.195) */
    R32(ADC_CCR) = (R32(ADC_CCR) & ~(3u << 16)) | (2u << 16); /* S: ADCPRE = 10, HSI/4; §12.15.20 p.306-307 */

    /* a. power-up */
    OUT[W_A_CR2_RESET] = R32(ADC_CR2);
    OUT[W_A_SR_RESET] = R32(ADC_SR);
    /* configuration bits that may be written only with ADON = 0 (§12.15.2 p.291-292, §12.15.3 p.296, §12.15.6 p.298) */
    R32(ADC_SMPR3) = (7u << 3) | (7u << 9) | (7u << 15); /* S: SMP1, SMP3, SMP5 = 384 cycles (ADON = 0); §12.15.6 p.298 */
    R32(ADC_CR1) = CR1_SCAN;                             /* S: SCAN = 1, RES = 00 (12-bit), PDI = PDD = 0 (ADON = 0); §12.15.2 p.291-293 */
    R32(ADC_CR2) = DELS_BASE;                            /* S: DELS = 011 (ADON = 0), EOCS = 0, DMA = 0, ALIGN = 0, CONT = 0; §12.15.3 p.295-296 */
    on(0xE102);
    OUT[W_A_CR2_ON] = R32(ADC_CR2);

    /* c. ready = ADONS; a sequence write is followed by RCNR = 0 */
    OUT[W_C_ADONS] = (R32(ADC_SR) >> 6) & 1u;
    seq(0u, 5u, 0u, 0u, 0xE301);
    OUT[W_C_RCNR] = (R32(ADC_SR) >> 8) & 1u;

    /* d. one conversion of channel 5 (EOCS = 0: EOC at the end of the sequence of one) */
    start();
    wait_set(ADC_SR, SR_EOC, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_D_STRT] = (R32(ADC_SR) >> 4) & 1u;
    OUT[W_D_SWSTART_AFTER] = (R32(ADC_CR2) >> 30) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_SR) >> 1) & 1u;

    /* e. scan 5, 1, 3 with EOCS = 1 (EOC after each conversion, §12.11.2 p.284-285), polled; reading DR clears EOC */
    R32(ADC_CR2) |= CR2_EOCS;                            /* S: EOCS = 1; §12.15.3 p.295 */
    seq(2u, 5u, 1u, 3u, 0xE501);
    start();
    for (int i = 0; i < 3; i++) {
        wait_set(ADC_SR, SR_EOC, 0xE502 + i);
        OUT[W_E_DATA0_CH5 + 2 * i] = R32(ADC_DR);
        OUT[W_E_EOC0_AFTER_READ + 2 * i] = (R32(ADC_SR) >> 1) & 1u;
    }
    OUT[W_E_OVR] = (R32(ADC_SR) >> 5) & 1u;
    /* EOC cleared by writing 0 (EOCS = 0 here, so no overrun logic applies, §12.11.3 p.285) */
    R32(ADC_CR2) &= ~CR2_EOCS;                           /* S: EOCS = 0; §12.15.3 p.295 */
    seq(0u, 1u, 0u, 0u, 0xE505);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE506);
    sr_clr(SR_EOC);
    OUT[W_E_EOC_AFTER_W0] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_E_DATA_AFTER_W0_CH1] = R32(ADC_DR);

    /* f. scan 5, 1, 3 by DMA1 channel 1 (ADC1 request, Table 55 p.255); DMA = 1, DDS = 0 */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(DMA_CCR1) = 0;                                   /* S: channel off while configured; §11.4.3 p.259-260 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear channel 1 flags; §11.4.2 p.258 */
    R32(DMA_CPAR1) = ADC_DR;                             /* S: procedure step 1; §11.3.3 p.251, §11.4.5 p.261 */
    R32(DMA_CMAR1) = (uint32_t)BUF;                      /* S: step 2; §11.3.3 p.251, §11.4.6 p.261 */
    R32(DMA_CNDTR1) = 3;                                 /* S: step 3; §11.3.3 p.251, §11.4.4 p.260 */
    R32(DMA_CCR1) = (2u << 10) | (2u << 8) | (1u << 7);  /* S: steps 4-5: MSIZE 32, PSIZE 32 (ADC word access, p.289), MINC, from peripheral; §11.4.3 p.259-260 */
    R32(DMA_CCR1) |= 1u;                                 /* S: step 6, EN; §11.3.3 p.251 */
    R32(ADC_CR2) |= CR2_DMA;                             /* S: DMA = 1, DDS = 0; §12.11.1 p.284, §12.15.3 p.295 */
    seq(2u, 5u, 1u, 3u, 0xE601);
    start();
    wait_set(DMA_ISR, 1u << 1, 0xE602);
    OUT[W_F_TCIF1] = (R32(DMA_ISR) >> 1) & 1u;
    OUT[W_F_CNDTR] = R32(DMA_CNDTR1);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§12.15.17 p.305): masked */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_SR) >> 5) & 1u;
    OUT[W_F_CR2_DMA_AFTER] = (R32(ADC_CR2) >> 8) & 1u;
    R32(ADC_CR2) &= ~CR2_DMA;                            /* S: DMA = 0 (not cleared by hardware); §12.11.1 p.284 */
    R32(DMA_CCR1) = 0;                                   /* S: channel off; §11.4.3 p.260 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear flags; §11.4.2 p.258 */

    /* g. overrun with EOCS = 1: channels 1 then 3, DR not read; DR keeps the last valid data (§12.11.4 p.285) */
    R32(ADC_CR2) |= CR2_EOCS;                            /* S: EOCS = 1 enables overrun detection; §12.11.2 p.284-285 */
    seq(1u, 1u, 3u, 0u, 0xE701);
    start();
    wait_set(ADC_SR, SR_OVR, 0xE702);
    OUT[W_G_OVR] = (R32(ADC_SR) >> 5) & 1u;
    OUT[W_G_EOC] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_G_DR] = R32(ADC_DR);
    {
        uint32_t rcnr = (R32(ADC_SR) >> 8) & 1u;
        OUT[W_G_RCNR_WHILE_OVR] = rcnr;
        sr_clr(SR_EOC | SR_STRT);                        /* OVR left at 1 */
        if (!rcnr) {
            R32(ADC_CR2) |= CR2_SWSTART;                 /* S: SWSTART while OVR = 1 (ADONS = 1, RCNR = 0); §12.15.3 p.294, §12.11.1 p.284 */
            OUT[W_G_EOC_SWSTART_WHILE_OVR] = appears(ADC_SR, SR_EOC);
        } else {
            OUT[W_G_EOC_SWSTART_WHILE_OVR] = 2u;         /* SWSTART not allowed (RCNR = 1): not tested */
        }
    }
    sr_clr(SR_OVR);
    OUT[W_G_OVR_AFTER_W0] = (R32(ADC_SR) >> 5) & 1u;
    wait_clr(ADC_SR, SR_RCNR, 0xE703);                   /* after clearing OVR wait RCNR = 0 (§12.11.4 p.285) */
    seq(0u, 3u, 0u, 0u, 0xE704);                         /* new sequence: any pending conversion is reset (§12.3.3 note p.270) */
    (void)R32(ADC_DR);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE705);
    OUT[W_G_RECOVER_DATA_CH3] = R32(ADC_DR);

    /* h. stop continuous conversions by rewriting SQR5 (§12.7.2 p.279), then power off */
    R32(ADC_CR2) = (R32(ADC_CR2) & ~CR2_EOCS) | CR2_CONT; /* S: EOCS = 0, CONT = 1; §12.15.3 p.295-296 */
    seq(0u, 3u, 0u, 0u, 0xE801);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE802);
    R32(ADC_SQR5) = 3u;                                  /* S: rewriting SQRx stops the regular conversions; §12.7.2 p.279, §12.3.3 note p.270 */
    wait_clr(ADC_SR, SR_RCNR, 0xE803);
    (void)R32(ADC_DR);
    sr_clr(SR_RCW0);
    OUT[W_H_EOC_AFTER_SQR_STOP] = appears(ADC_SR, SR_EOC);
    R32(ADC_CR2) &= ~CR2_CONT;                           /* S: CONT = 0; §12.15.3 p.296 */
    off(0xE804);
    OUT[W_H_ADONS_AFTER_OFF] = (R32(ADC_SR) >> 6) & 1u;
    OUT[W_H_CR2_AFTER_OFF] = R32(ADC_CR2);

    /* i1. freeze mode (DELS = 001): the next conversion waits until DR is read or EOC is cleared (§12.9 p.279-280) */
    R32(ADC_CR2) = CR2_DELS(1u) | CR2_CONT;              /* S: DELS = 001 (ADON = 0), CONT = 1, EOCS = 0, DMA = 0; §12.15.3 p.295-296 */
    on(0xE901);
    seq(0u, 3u, 0u, 0u, 0xE902);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE903);
    sr_clr(SR_STRT);                                     /* EOC kept */
    OUT[W_I_FREEZE_STRT_UNREAD] = appears(ADC_SR, SR_STRT);
    OUT[W_I_FREEZE_OVR] = (R32(ADC_SR) >> 5) & 1u;
    OUT[W_I_FREEZE_DATA_CH3] = R32(ADC_DR);
    OUT[W_I_FREEZE_STRT_AFTER_READ] = appears(ADC_SR, SR_STRT);
    wait_set(ADC_SR, SR_EOC, 0xE904);
    sr_clr(SR_STRT | SR_EOC);                            /* release by clearing EOC (written 0), not by reading DR */
    OUT[W_I_FREEZE_STRT_AFTER_EOC_W0] = appears(ADC_SR, SR_STRT);
    R32(ADC_SQR5) = 3u;                                  /* S: stop by rewriting SQR5; §12.7.2 p.279 */
    wait_clr(ADC_SR, SR_RCNR, 0xE905);
    R32(ADC_CR2) &= ~CR2_CONT;                           /* S: CONT = 0; §12.15.3 p.296 */
    (void)R32(ADC_DR);
    off(0xE906);

    /* i2. resolution (CR1.RES, ADON = 0) with left alignment: half-word based, except 6-bit which is byte based (§12.4 p.276) */
    R32(ADC_CR1) = CR1_SCAN | CR1_RES(2u);               /* S: RES = 10, 8-bit (ADON = 0); §12.15.2 p.291 */
    R32(ADC_CR2) = DELS_BASE | CR2_ALIGN;                /* S: ALIGN = 1 (left: half-word basis for 8-bit); §12.15.3 p.295, §12.4 p.276 */
    on(0xE907);
    seq(0u, 3u, 0u, 0u, 0xE908);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE909);
    OUT[W_I_RES8_LEFT_CH3] = R32(ADC_DR);
    off(0xE90A);
    R32(ADC_CR1) = CR1_SCAN | CR1_RES(3u);               /* S: RES = 11, 6-bit (ADON = 0), ALIGN stays 1; §12.15.2 p.291 */
    on(0xE90B);
    seq(0u, 5u, 0u, 0u, 0xE90C);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE90D);
    OUT[W_I_RES6_LEFT_CH5] = R32(ADC_DR);
    off(0xE90E);
    R32(ADC_CR1) = CR1_SCAN;                             /* S: RES = 00, 12-bit (ADON = 0); §12.15.2 p.291 */
    on(0xE90F);
    seq(0u, 3u, 0u, 0u, 0xE910);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE911);
    OUT[W_I_LEFT12_CH3] = R32(ADC_DR);
    off(0xE912);

    /* i3. PDI = 1 (powered down while idle): ADONS is the image of ADON, conversions still run (§12.3.1 p.269, §12.10 p.282) */
    R32(ADC_CR2) = DELS_BASE;                            /* S: ALIGN = 0; §12.15.3 p.295 */
    R32(ADC_CR1) = CR1_SCAN | CR1_PDI;                   /* S: PDI = 1 (ADON = 0); §12.15.2 p.292 */
    on(0xE913);
    OUT[W_I_PDI_ADONS] = (R32(ADC_SR) >> 6) & 1u;
    seq(0u, 5u, 0u, 0u, 0xE914);
    start();
    wait_set(ADC_SR, SR_EOC, 0xE915);
    OUT[W_I_PDI_DATA_CH5] = R32(ADC_DR);
    off(0xE916);

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
