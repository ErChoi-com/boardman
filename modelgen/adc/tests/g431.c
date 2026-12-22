/* ADC1 expected-behaviour firmware for STM32G431 (RM0440 Rev 9), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF+ = 3.3 V): ADC1_IN1 0.5, ADC1_IN3 1.5, ADC1_IN5 2.5 (single-ended).
   Pins (device datasheet, not the RM; RM0440 §21.4.4 p.598 refers to it): IN1 = PA0, IN3 = PA2, IN5 = PB14. */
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
#define W_A_CR_RESET 4
#define W_A_CR_AFTER_REGULATOR 5
#define W_B_CR_AFTER_CAL 6
#define W_B_CALFACT_S 7
#define W_B_CALFACT_D 8
#define W_C_ADRDY 9
#define W_C_ADEN 10
#define W_C_ADRDY_AFTER_W1 11
#define W_D_EOC 12
#define W_D_EOS 13
#define W_D_ADSTART_AFTER 14
#define W_D_DATA_CH5 15
#define W_D_EOC_AFTER_READ 16
#define W_D_EOS_AFTER_READ 17
#define W_D_EOS_AFTER_W1 18
#define W_E_DATA0_CH5 19
#define W_E_EOC0_AFTER_READ 20
#define W_E_DATA1_CH1 21
#define W_E_EOC1_AFTER_READ 22
#define W_E_DATA2_CH3 23
#define W_E_EOC2_AFTER_READ 24
#define W_E_EOS 25
#define W_E_OVR 26
#define W_E_EOC_AFTER_W1 27
#define W_E_DATA_AFTER_W1_CH1 28
#define W_F_TCIF1 29
#define W_F_CNDTR 30
#define W_F_BUF0_CH5 31
#define W_F_BUF1_CH1 32
#define W_F_BUF2_CH3 33
#define W_F_OVR 34
#define W_G_OVR 35
#define W_G_EOC 36
#define W_G_DR_OVRMOD0 37
#define W_H_ADSTP_ADSTART_AFTER 38
#define W_H_ADEN_AFTER_ADSTP 39
#define W_H_CR_AFTER_ADDIS 40
#define W_H_ADRDY_AFTER_ADDIS 41
#define W_I_OVR_OVRMOD1 42
#define W_I_DR_OVRMOD1 43
#define W_I_RES8_CH3 44
#define W_I_RES6_LEFT_CH5 45
#define W_I_CALFACT_WRITTEN 46
#define W_I_CALFACT_READBACK_EQ 47
#define W_I_ADEN_RIGHT_AFTER_CAL 48
#define W_I_ADRDY_RIGHT_AFTER_CAL 49
#define W_I_CR_AFTER_DEEPPWD 50
#define N_WORDS 51
/* END WORDS */

/* Addresses: RM0440 §2.2.2 Table 3 (memory map) p.84-85; offsets from each register's section. */
#define RCC          0x40021000u
#define RCC_AHB1ENR  (RCC + 0x48u)
#define RCC_AHB2ENR  (RCC + 0x4Cu)
#define RCC_CCIPR    (RCC + 0x88u)
#define GPIOA_MODER  0x48000000u
#define GPIOB_MODER  0x48000400u
#define ADC1         0x50000000u
#define ADC_ISR      (ADC1 + 0x00u)
#define ADC_CR       (ADC1 + 0x08u)
#define ADC_CFGR     (ADC1 + 0x0Cu)
#define ADC_SMPR1    (ADC1 + 0x14u)
#define ADC_SQR1     (ADC1 + 0x30u)
#define ADC_DR       (ADC1 + 0x40u)
#define ADC_CALFACT  (ADC1 + 0xB4u)
#define ADC12_CCR    (ADC1 + 0x300u + 0x08u)
#define DMA1         0x40020000u
#define DMA_ISR      (DMA1 + 0x00u)
#define DMA_IFCR     (DMA1 + 0x04u)
#define DMA_CCR1     (DMA1 + 0x08u)
#define DMA_CNDTR1   (DMA1 + 0x0Cu)
#define DMA_CPAR1    (DMA1 + 0x10u)
#define DMA_CMAR1    (DMA1 + 0x14u)
#define DMAMUX_C0CR  0x40020800u

#define ISR_ADRDY (1u << 0)
#define ISR_EOC   (1u << 2)
#define ISR_EOS   (1u << 3)
#define ISR_OVR   (1u << 4)
#define ISR_CONV  0x1Eu              /* EOSMP, EOC, EOS, OVR */
#define CR_ADEN   (1u << 0)
#define CR_ADDIS  (1u << 1)
#define CR_ADSTART (1u << 2)
#define CR_ADSTP  (1u << 4)
#define CR_ADVREGEN (1u << 28)
#define CR_DEEPPWD (1u << 29)
#define CR_ADCAL  (1u << 31)
#define CR_RS     (CR_ADCAL | (1u << 5) | CR_ADSTP | (1u << 3) | CR_ADSTART | CR_ADDIS | CR_ADEN)  /* "rs" bits */
#define CFGR_DMAEN (1u << 0)
#define CFGR_RES_8 (2u << 3)
#define CFGR_RES_6 (3u << 3)
#define CFGR_OVRMOD (1u << 12)
#define CFGR_CONT (1u << 13)
#define CFGR_ALIGN (1u << 15)
#define CFGR_JQDIS (1u << 31)
#define SQR1(l, a, b, c) ((l) | ((a) << 6) | ((b) << 12) | ((c) << 18))
#define VREG_DELAY 20000u    /* tADCVREG_STUP is a datasheet value (tens of us); this is far longer at 16 MHz */
#define POSTCAL_DELAY 1000u  /* ADEN not before 4 ADC clock cycles after ADCAL clears (§21.4.9 p.607) */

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
static void delay(uint32_t n) { for (volatile uint32_t i = 0; i < n; i++) {} }
/* set one ADC_CR command bit without writing 1 to the other "rs" bits */
static void cr_cmd(uint32_t bit)
{
    R32(ADC_CR) = (R32(ADC_CR) & ~CR_RS) | bit;          /* S: ADC_CR command bits (rs); §21.7.3 p.681-684 */
}
static void start(void)
{
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear EOSMP/EOC/EOS/OVR by writing 1 (EOC must not be high at ADSTART); §21.7.1 p.677-678, §21.4.15 p.613 */
    cr_cmd(CR_ADSTART);                                  /* S: ADSTART with ADEN = 1, ADDIS = 0; §21.4.15 p.613, §21.7.3 p.683 */
}
static void enable(uint32_t code)
{
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 1, clear ADRDY; §21.4.9 p.607 */
    cr_cmd(CR_ADEN);                                     /* S: enable step 2, ADEN; §21.4.9 p.607 */
    wait_set(ADC_ISR, ISR_ADRDY, code);                  /* enable step 3: wait ADRDY */
}
/* stop regular conversions if any (ADSTP), then disable (ADDIS) */
static void stop_disable(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: disable step 1, ADSTP; §21.4.9 p.608, §21.4.17 p.614 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    cr_cmd(CR_ADDIS);                                    /* S: disable step 2, ADDIS; §21.4.9 p.608 */
    wait_clr(ADC_CR, CR_ADEN, code + 1);                 /* disable step 3: wait ADEN = 0 */
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* clocks: SYSCLK = HSI16 after reset; ADC1/2 kernel clock = SYSCLK, CKMODE = 00, PRESC = /1 */
    R32(RCC_AHB1ENR) |= (1u << 0) | (1u << 2);           /* S: DMA1EN, DMAMUX1EN; §7.4.14 p.305-306 */
    R32(RCC_AHB2ENR) |= (1u << 0) | (1u << 1) | (1u << 13); /* S: GPIOAEN, GPIOBEN, ADC12EN; §7.4.15 p.306-307 */
    R32(RCC_CCIPR) = (R32(RCC_CCIPR) & ~(3u << 28)) | (2u << 28); /* S: ADC12SEL = 10, system clock; §7.4.26 p.322-323, §7.2.11 p.281 */
    R32(GPIOA_MODER) |= (3u << 0) | (3u << 4);           /* S: PA0, PA2 analog; §9.4.1 p.355, §9.3 p.349 */
    R32(GPIOB_MODER) |= (3u << 28);                      /* S: PB14 analog; §9.4.1 p.355 */
    R32(ADC12_CCR) &= ~((3u << 16) | (0xFu << 18));      /* S: CKMODE = 00 (kernel clock), PRESC = 0000, ADCs disabled; §21.4.3 p.596, §21.8.2 p.707 */

    /* a. power-up: leave Deep-power-down, enable the regulator, wait tADCVREG_STUP */
    OUT[W_A_CR_RESET] = R32(ADC_CR);
    R32(ADC_CR) = 0;                                     /* S: step 1 DEEPPWD = 0; §21.4.6 p.603 */
    R32(ADC_CR) = CR_ADVREGEN;                           /* S: step 2 ADVREGEN = 1; §21.4.6 p.603 */
    delay(VREG_DELAY);                                   /* step 3: startup time, datasheet value */
    OUT[W_A_CR_AFTER_REGULATOR] = R32(ADC_CR);

    /* b. calibration, single-ended (ADCALDIF = 0), with ADEN = 0 */
    cr_cmd(CR_ADCAL);                                    /* S: calibration steps 1-4 (ADCALDIF stays 0); §21.4.8 p.605 */
    wait_clr(ADC_CR, CR_ADCAL, 0xE201);                  /* step 5 */
    OUT[W_B_CR_AFTER_CAL] = R32(ADC_CR);
    OUT[W_B_CALFACT_S] = R32(ADC_CALFACT) & 0x7Fu;       /* step 6: factor in CALFACT_S */
    OUT[W_B_CALFACT_D] = (R32(ADC_CALFACT) >> 16) & 0x7Fu;
    uint32_t calS = R32(ADC_CALFACT) & 0x7Fu;

    /* c. enable, ADRDY */
    delay(POSTCAL_DELAY);
    enable(0xE301);
    OUT[W_C_ADRDY] = R32(ADC_ISR) & ISR_ADRDY;
    OUT[W_C_ADEN] = R32(ADC_CR) & CR_ADEN;
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 4, clear ADRDY (optional); §21.4.9 p.607 */
    OUT[W_C_ADRDY_AFTER_W1] = R32(ADC_ISR) & ISR_ADRDY;

    /* configuration: regular-conversion bits are written with ADEN = 1 and ADSTART = 0 (§21.4.10 p.608) */
    R32(ADC_SMPR1) = (6u << 3) | (6u << 9) | (6u << 15); /* S: SMP1, SMP3, SMP5 = 247.5 cycles; §21.7.6 p.691 */
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: 12-bit, right aligned, single, SW trigger, OVRMOD = 0, no DMA (JQDIS kept at reset 1); §21.7.4 p.684-688 */

    /* d. one conversion of channel 5 */
    R32(ADC_SQR1) = SQR1(0u, 5u, 0u, 0u);                /* S: L = 0, SQ1 = 5; §21.7.11 p.694 */
    start();
    wait_set(ADC_ISR, ISR_EOS, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_D_ADSTART_AFTER] = (R32(ADC_CR) >> 2) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS_AFTER_READ] = (R32(ADC_ISR) >> 3) & 1u;
    R32(ADC_ISR) = ISR_EOS;                              /* S: EOS cleared by writing 1; §21.4.24 p.633 */
    OUT[W_D_EOS_AFTER_W1] = (R32(ADC_ISR) >> 3) & 1u;

    /* e. sequence 5, 1, 3 polled on EOC, which reading DR clears */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §21.7.11 p.694 */
    start();
    for (int i = 0; i < 3; i++) {
        wait_set(ADC_ISR, ISR_EOC, 0xE501 + i);
        OUT[W_E_DATA0_CH5 + 2 * i] = R32(ADC_DR);
        OUT[W_E_EOC0_AFTER_READ + 2 * i] = (R32(ADC_ISR) >> 2) & 1u;
    }
    wait_set(ADC_ISR, ISR_EOS, 0xE504);
    OUT[W_E_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_E_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    wait_clr(ADC_CR, CR_ADSTART, 0xE505);
    R32(ADC_SQR1) = SQR1(0u, 1u, 0u, 0u);                /* S: L = 0, SQ1 = 1; §21.7.11 p.694 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE506);
    R32(ADC_ISR) = ISR_EOC;                              /* S: EOC cleared by writing 1; §21.4.23 p.633 */
    OUT[W_E_EOC_AFTER_W1] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_E_DATA_AFTER_W1_CH1] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE507);

    /* f. sequence 5, 1, 3 by DMA1 channel 1 through DMAMUX channel 0 (request 5 = ADC1) */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(DMA_CCR1) = 0;                                   /* S: channel off while configured; §12.6.3 p.411 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear channel 1 flags; §12.6.2 p.409 */
    R32(DMA_CPAR1) = ADC_DR;                             /* S: step 1; §12.4.5 p.402 */
    R32(DMA_CMAR1) = (uint32_t)BUF;                      /* S: step 2; §12.4.5 p.402 */
    R32(DMA_CNDTR1) = 3;                                 /* S: step 3; §12.4.5 p.402 */
    R32(DMA_CCR1) = (2u << 10) | (2u << 8) | (1u << 7);  /* S: step 4: MSIZE 32, PSIZE 32, MINC, read from peripheral, not circular; §12.4.5 p.402, §12.6.3 p.411 */
    R32(DMAMUX_C0CR) = 5u;                               /* S: DMAREQ_ID = 5 (ADC1), DMAMUX ch0 -> DMA1 ch1; §13.3.2 p.419-420 Table 93, §13.4.3 p.424 */
    R32(DMA_CCR1) |= 1u;                                 /* S: EN last; §13.4.3 p.424, §12.4.5 p.403 */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_DMAEN;             /* S: DMAEN = 1, DMACFG = 0 (one shot); §21.4.26 p.641, §21.7.4 p.688 */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §21.7.11 p.694 */
    start();
    wait_set(DMA_ISR, 1u << 1, 0xE601);
    OUT[W_F_TCIF1] = (R32(DMA_ISR) >> 1) & 1u;
    OUT[W_F_CNDTR] = R32(DMA_CNDTR1);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§21.7.15 p.698): masked */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §21.4.17 p.614 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE602);
    }
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: DMAEN = 0 (ADSTART = 0); §21.7.4 p.688 */
    R32(DMA_CCR1) = 0;                                   /* S: channel off; §12.6.3 p.411 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear flags; §12.6.2 p.409 */
    (void)R32(ADC_DR);

    /* g. overrun, OVRMOD = 0: channels 1 then 3, DR not read; DR keeps the old data (§21.4.26 p.640) */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §21.7.11 p.694 */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE701);
    OUT[W_G_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_G_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_G_DR_OVRMOD0] = R32(ADC_DR);
    delay(ABSENT);
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §21.4.17 p.614 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE702);
    }
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear OVR etc. by writing 1; §21.7.1 p.678 */

    /* h. stop: continuous conversions stopped with ADSTP, then ADDIS */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_CONT;              /* S: CONT = 1; §21.7.4 p.687 */
    R32(ADC_SQR1) = SQR1(0u, 3u, 0u, 0u);                /* S: L = 0, SQ1 = 3; §21.7.11 p.694 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE801);
    cr_cmd(CR_ADSTP);                                    /* S: ADSTP; §21.4.17 p.614, §21.7.3 p.682 */
    wait_clr(ADC_CR, CR_ADSTP | CR_ADSTART, 0xE802);
    OUT[W_H_ADSTP_ADSTART_AFTER] = R32(ADC_CR) & (CR_ADSTP | CR_ADSTART);
    OUT[W_H_ADEN_AFTER_ADSTP] = R32(ADC_CR) & CR_ADEN;
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: CONT = 0; §21.7.4 p.687 */
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags; §21.7.1 p.678 */
    cr_cmd(CR_ADDIS);                                    /* S: ADDIS; §21.4.9 p.608 */
    wait_clr(ADC_CR, CR_ADEN, 0xE803);
    OUT[W_H_CR_AFTER_ADDIS] = R32(ADC_CR);
    OUT[W_H_ADRDY_AFTER_ADDIS] = R32(ADC_ISR) & ISR_ADRDY;

    /* i1. overrun with OVRMOD = 1: DR holds the newest data (§21.4.26 p.640, §21.7.4 p.687) */
    enable(0xE901);
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_OVRMOD;            /* S: OVRMOD = 1; §21.7.4 p.687 */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §21.7.11 p.694 */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE902);
    OUT[W_I_OVR_OVRMOD1] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_DR_OVRMOD1] = R32(ADC_DR);
    delay(ABSENT);
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §21.4.17 p.614 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE903);
    }
    (void)R32(ADC_DR);

    /* i2. resolution in CFGR bits 4:3 (§21.7.4 p.687); 6-bit left-aligned data are byte aligned (Fig.117 p.638) */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_RES_8;             /* S: RES = 10, 8-bit; §21.7.4 p.687 */
    R32(ADC_SQR1) = SQR1(0u, 3u, 0u, 0u);                /* S: L = 0, SQ1 = 3; §21.7.11 p.694 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE904);
    OUT[W_I_RES8_CH3] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE905);
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_RES_6 | CFGR_ALIGN; /* S: RES = 11 (6-bit), ALIGN = 1; §21.7.4 p.686-687 */
    R32(ADC_SQR1) = SQR1(0u, 5u, 0u, 0u);                /* S: L = 0, SQ1 = 5; §21.7.11 p.694 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE906);
    OUT[W_I_RES6_LEFT_CH5] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE907);
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: back to 12-bit, right aligned; §21.7.4 p.686-687 */

    /* i3. calibration factor written while ADEN = 1 and ADSTART = 0 (§21.4.8 p.605, §21.7.22 p.704) */
    {
        uint32_t f = calS ^ 1u;
        R32(ADC_CALFACT) = f;                            /* S: CALFACT_S written with ADEN = 1, ADSTART = 0; §21.4.8 p.605-606, §21.7.22 p.704 */
        OUT[W_I_CALFACT_WRITTEN] = f;
        OUT[W_I_CALFACT_READBACK_EQ] = ((R32(ADC_CALFACT) & 0x7Fu) == f) ? 1u : 0u;
        R32(ADC_CALFACT) = calS;                         /* S: restore the calibrated factor; §21.4.8 p.606 */
    }

    /* i4. ADEN cannot be set during four ADC clock cycles after ADCAL clears (§21.4.9 p.607 caution).
           ADC clock made slow (SYSCLK/256) so that the window is about 1000 CPU cycles. */
    stop_disable(0xE908);
    R32(ADC12_CCR) = (R32(ADC12_CCR) & ~(0xFu << 18)) | (0xBu << 18); /* S: PRESC = 1011, /256, ADCs disabled; §21.8.2 p.707 */
    cr_cmd(CR_ADCAL);                                    /* S: calibration with ADEN = 0; §21.4.8 p.605 */
    wait_clr(ADC_CR, CR_ADCAL, 0xE90A);
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: clear ADRDY; §21.4.9 p.607 */
    cr_cmd(CR_ADEN);                                     /* S: ADEN at once after ADCAL = 0 (within the 4-cycle window); §21.4.9 p.607 caution */
    OUT[W_I_ADEN_RIGHT_AFTER_CAL] = R32(ADC_CR) & CR_ADEN;
    OUT[W_I_ADRDY_RIGHT_AFTER_CAL] = appears(ADC_ISR, ISR_ADRDY);
    if (R32(ADC_CR) & CR_ADEN) stop_disable(0xE90B);

    /* i5. writing DEEPPWD = 1 clears ADVREGEN (§21.4.6 p.603 note) */
    R32(ADC_CR) = CR_DEEPPWD | CR_ADVREGEN;              /* S: DEEPPWD = 1 with ADC disabled; §21.4.6 p.603, §21.7.3 p.681 */
    OUT[W_I_CR_AFTER_DEEPPWD] = R32(ADC_CR);

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
