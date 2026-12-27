/* ADC1 expected-behaviour firmware for STM32L476 (RM0351 Rev 11), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF+ = 3.3 V): ADC1_IN1 0.5, ADC1_IN3 1.5, ADC1_IN5 2.5 (single-ended).
   Pins (device datasheet; RM0351 §18.4.4 p.509 names only the ADC inputs): IN1 = PC0, IN3 = PC2, IN5 = PA0. */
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
#define W_I_AUTDLY_OVR 48
#define W_I_AUTDLY_DATA0_CH1 49
#define W_I_AUTDLY_DATA1_CH3 50
#define W_I_OFFSET_CH3 51
#define W_I_OFFSET_NEG_CH1 52
#define W_I_ADEN_RIGHT_AFTER_CAL 53
#define W_I_ADRDY_RIGHT_AFTER_CAL 54
#define W_I_SYNC_CLOCK_CH5 55
#define W_I_ASCR_OPEN_CH5 56
#define W_I_ASCR_CLOSED_CH5 57
#define W_I_CR_AFTER_DEEPPWD 58
#define N_WORDS 59
/* END WORDS */

/* Addresses: RM0351 Table 1 (memory map, STM32L47x/L48x) p.79-80; offsets from each register's section. */
#define RCC          0x40021000u
#define RCC_AHB1ENR  (RCC + 0x48u)
#define RCC_AHB2ENR  (RCC + 0x4Cu)
#define RCC_CCIPR    (RCC + 0x88u)
#define GPIOA_MODER  0x48000000u
#define GPIOA_ASCR   0x4800002Cu
#define GPIOC_MODER  0x48000800u
#define GPIOC_ASCR   0x4800082Cu
#define ADC1         0x50040000u
#define ADC_ISR      (ADC1 + 0x00u)
#define ADC_CR       (ADC1 + 0x08u)
#define ADC_CFGR     (ADC1 + 0x0Cu)
#define ADC_SMPR1    (ADC1 + 0x14u)
#define ADC_SQR1     (ADC1 + 0x30u)
#define ADC_DR       (ADC1 + 0x40u)
#define ADC_OFR1     (ADC1 + 0x60u)
#define ADC_CALFACT  (ADC1 + 0xB4u)
#define ADC123_CCR   (ADC1 + 0x300u + 0x08u)
#define DMA1         0x40020000u
#define DMA_ISR      (DMA1 + 0x00u)
#define DMA_IFCR     (DMA1 + 0x04u)
#define DMA_CCR1     (DMA1 + 0x08u)
#define DMA_CNDTR1   (DMA1 + 0x0Cu)
#define DMA_CPAR1    (DMA1 + 0x10u)
#define DMA_CMAR1    (DMA1 + 0x14u)
#define DMA1_CSELR   (DMA1 + 0xA8u)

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
#define CFGR_ALIGN (1u << 5)         /* bit 5 here (§18.7.4 p.592) */
#define CFGR_CONT (1u << 13)
#define CFGR_AUTDLY (1u << 14)
#define OFR_EN (1u << 31)
#define OFR_CH(n) ((uint32_t)(n) << 26)
#define CFGR_JQDIS (1u << 31)
#define SQR1(l, a, b, c) ((l) | ((a) << 6) | ((b) << 12) | ((c) << 18))
#define VREG_DELAY 20000u    /* tADCVREG_STUP is a datasheet value (tens of us); this is far longer at 4 MHz */
#define POSTCAL_DELAY 1000u  /* ADEN not before 4 ADC clock cycles after ADCAL clears (§18.4.9 p.516) */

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
    R32(ADC_CR) = (R32(ADC_CR) & ~CR_RS) | bit;          /* S: ADC_CR command bits (rs); §18.7.3 p.586-588 */
}
static void start(void)
{
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear EOSMP/EOC/EOS/OVR by writing 1 (EOC must not be high at ADSTART); §18.7.1 p.583, §18.4.15 p.521 */
    cr_cmd(CR_ADSTART);                                  /* S: ADSTART with ADEN = 1, ADDIS = 0; §18.4.15 p.521, §18.7.3 p.588 */
}
static void enable(uint32_t code)
{
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 1, clear ADRDY; §18.4.9 p.516 */
    cr_cmd(CR_ADEN);                                     /* S: enable step 2, ADEN; §18.4.9 p.516 */
    wait_set(ADC_ISR, ISR_ADRDY, code);                  /* enable step 3: wait ADRDY */
}
/* stop regular conversions if any (ADSTP), then disable (ADDIS) */
static void stop_disable(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: disable step 1, ADSTP; §18.4.9 p.517, §18.4.17 p.522 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    cr_cmd(CR_ADDIS);                                    /* S: disable step 2, ADDIS; §18.4.9 p.517 */
    wait_clr(ADC_CR, CR_ADEN, code + 1);                 /* disable step 3: wait ADEN = 0 */
}

/* one conversion of channel ch; uses codes n (EOC) and n + 1 (ADSTART clear) */
static uint32_t one(uint32_t ch, uint32_t code)
{
    R32(ADC_SQR1) = SQR1(0u, ch, 0u, 0u);                /* S: L = 0, SQ1 = ch; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_EOC, code);
    uint32_t v = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, code + 1);
    return v;
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* clocks: SYSCLK = MSI 4 MHz after reset (§6.2 p.206); ADC clock = SYSCLK (ADCSEL = 11), CKMODE = 00, PRESC = /1 */
    R32(RCC_AHB1ENR) |= (1u << 0);                       /* S: DMA1EN; §6.4.16 p.250-251 */
    R32(RCC_AHB2ENR) |= (1u << 0) | (1u << 2) | (1u << 13); /* S: GPIOAEN, GPIOCEN, ADCEN; §6.4.17 p.252-253 */
    R32(RCC_CCIPR) |= (3u << 28);                        /* S: ADCSEL = 11, system clock (reset 00 = no clock); §6.4.28 p.270-271, §6.2.13 p.218 */
    R32(GPIOA_MODER) |= (3u << 0);                       /* S: PA0 analog; §8.5.1 p.306 */
    R32(GPIOC_MODER) |= (3u << 0) | (3u << 4);           /* S: PC0, PC2 analog; §8.5.1 p.306 */
    R32(GPIOA_ASCR) |= (1u << 0);                        /* S: ASC0 = 1, PA0 connected to the ADC (STM32L47x/L48x only); §8.5.12 p.313, §18.4.11 p.518 */
    R32(GPIOC_ASCR) |= (1u << 0) | (1u << 2);            /* S: ASC0, ASC2 = 1, PC0 and PC2 connected to the ADC; §8.5.12 p.313, §18.4.11 p.518 */
    R32(ADC123_CCR) &= ~((3u << 16) | (0xFu << 18));     /* S: CKMODE = 00 (ADC clock from RCC), PRESC = 0000, ADCs disabled; §18.4.3 p.507-508, §18.8.2 p.611 */

    /* a. power-up: leave Deep-power-down, enable the regulator, wait tADCVREG_STUP */
    OUT[W_A_CR_RESET] = R32(ADC_CR);
    R32(ADC_CR) = 0;                                     /* S: step 1 DEEPPWD = 0; §18.4.6 p.512 */
    R32(ADC_CR) = CR_ADVREGEN;                           /* S: step 2 ADVREGEN = 1; §18.4.6 p.512 */
    delay(VREG_DELAY);                                   /* step 3: startup time, datasheet value */
    OUT[W_A_CR_AFTER_REGULATOR] = R32(ADC_CR);

    /* b. calibration, single-ended (ADCALDIF = 0), with ADEN = 0 */
    cr_cmd(CR_ADCAL);                                    /* S: calibration steps 1-4 (ADCALDIF stays 0); §18.4.8 p.514 */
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
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 4, clear ADRDY (optional); §18.4.9 p.516 */
    OUT[W_C_ADRDY_AFTER_W1] = R32(ADC_ISR) & ISR_ADRDY;

    /* configuration: regular-conversion bits are written with ADEN = 1 and ADSTART = 0 (§18.4.10 p.517) */
    R32(ADC_SMPR1) = (7u << 3) | (7u << 9) | (7u << 15); /* S: SMP1, SMP3, SMP5 = 640.5 cycles; §18.7.6 p.596 */
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: 12-bit, right aligned, single, SW trigger, OVRMOD = 0, no DMA (JQDIS kept at reset 1); §18.7.4 p.589-593 */

    /* d. one conversion of channel 5 */
    R32(ADC_SQR1) = SQR1(0u, 5u, 0u, 0u);                /* S: L = 0, SQ1 = 5; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_EOS, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_D_ADSTART_AFTER] = (R32(ADC_CR) >> 2) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS_AFTER_READ] = (R32(ADC_ISR) >> 3) & 1u;
    R32(ADC_ISR) = ISR_EOS;                              /* S: EOS cleared by writing 1; §18.4.24 p.538 */
    OUT[W_D_EOS_AFTER_W1] = (R32(ADC_ISR) >> 3) & 1u;

    /* e. sequence 5, 1, 3 polled on EOC, which reading DR clears */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §18.7.11 p.599-600 */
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
    R32(ADC_SQR1) = SQR1(0u, 1u, 0u, 0u);                /* S: L = 0, SQ1 = 1; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE506);
    R32(ADC_ISR) = ISR_EOC;                              /* S: EOC cleared by writing 1; §18.4.23 p.538 */
    OUT[W_E_EOC_AFTER_W1] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_E_DATA_AFTER_W1_CH1] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE507);

    /* f. sequence 5, 1, 3 by DMA1 channel 1 (DMA_CSELR.C1S = 0000 = ADC1; no DMAMUX) */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(DMA_CCR1) = 0;                                   /* S: channel off while configured; §11.6.3 p.355-357 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear channel 1 flags; §11.6.2 p.353-354 */
    R32(DMA_CPAR1) = ADC_DR;                             /* S: step 1; §11.4.5 p.346 */
    R32(DMA_CMAR1) = (uint32_t)BUF;                      /* S: step 2; §11.4.5 p.346 */
    R32(DMA_CNDTR1) = 3;                                 /* S: step 3; §11.4.5 p.346 */
    R32(DMA_CCR1) = (2u << 10) | (2u << 8) | (1u << 7);  /* S: step 4: MSIZE 32, PSIZE 32, MINC, read from peripheral, not circular; §11.4.5 p.346, §11.6.3 p.355-357 */
    R32(DMA1_CSELR) &= ~0xFu;                            /* S: C1S = 0000, ADC1 on DMA1 channel 1; §11.3.2 Table 46 p.341, §11.6.7 p.359-360 */
    R32(DMA_CCR1) |= 1u;                                 /* S: EN last; §11.4.5 p.346 */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_DMAEN;             /* S: DMAEN = 1, DMACFG = 0 (one shot); §18.4.26 p.546, §18.7.4 p.593 */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §18.7.11 p.599-600 */
    start();
    wait_set(DMA_ISR, 1u << 1, 0xE601);
    OUT[W_F_TCIF1] = (R32(DMA_ISR) >> 1) & 1u;
    OUT[W_F_CNDTR] = R32(DMA_CNDTR1);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§18.7.15 p.603): masked */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §18.4.17 p.522 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE602);
    }
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: DMAEN = 0 (ADSTART = 0); §18.7.4 p.593 */
    R32(DMA_CCR1) = 0;                                   /* S: channel off; §11.6.3 p.355-357 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear flags; §11.6.2 p.353-354 */
    (void)R32(ADC_DR);

    /* g. overrun, OVRMOD = 0: channels 1 then 3, DR not read; DR keeps the old data (§18.4.26 p.544) */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE701);
    OUT[W_G_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_G_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_G_DR_OVRMOD0] = R32(ADC_DR);
    delay(ABSENT);
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §18.4.17 p.522 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE702);
    }
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear OVR etc. by writing 1; §18.7.1 p.583 */

    /* h. stop: continuous conversions stopped with ADSTP, then ADDIS */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_CONT;              /* S: CONT = 1; §18.7.4 p.591 */
    R32(ADC_SQR1) = SQR1(0u, 3u, 0u, 0u);                /* S: L = 0, SQ1 = 3; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE801);
    cr_cmd(CR_ADSTP);                                    /* S: ADSTP; §18.4.17 p.522, §18.7.3 p.587 */
    wait_clr(ADC_CR, CR_ADSTP | CR_ADSTART, 0xE802);
    OUT[W_H_ADSTP_ADSTART_AFTER] = R32(ADC_CR) & (CR_ADSTP | CR_ADSTART);
    OUT[W_H_ADEN_AFTER_ADSTP] = R32(ADC_CR) & CR_ADEN;
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: CONT = 0; §18.7.4 p.591 */
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags; §18.7.1 p.583 */
    cr_cmd(CR_ADDIS);                                    /* S: ADDIS; §18.4.9 p.517 */
    wait_clr(ADC_CR, CR_ADEN, 0xE803);
    OUT[W_H_CR_AFTER_ADDIS] = R32(ADC_CR);
    OUT[W_H_ADRDY_AFTER_ADDIS] = R32(ADC_ISR) & ISR_ADRDY;

    /* i1. overrun with OVRMOD = 1: DR holds the newest data (§18.4.26 p.544, §18.7.4 p.592) */
    enable(0xE901);
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_OVRMOD;            /* S: OVRMOD = 1; §18.7.4 p.592 */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE902);
    OUT[W_I_OVR_OVRMOD1] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_DR_OVRMOD1] = R32(ADC_DR);
    delay(ABSENT);
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §18.4.17 p.522 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE903);
    }
    (void)R32(ADC_DR);

    /* i2. resolution in CFGR bits 4:3 (§18.7.4 p.592); 6-bit left-aligned data are byte aligned (Fig.98 p.543) */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_RES_8;             /* S: RES = 10, 8-bit; §18.7.4 p.592 */
    R32(ADC_SQR1) = SQR1(0u, 3u, 0u, 0u);                /* S: L = 0, SQ1 = 3; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE904);
    OUT[W_I_RES8_CH3] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE905);
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_RES_6 | CFGR_ALIGN; /* S: RES = 11 (6-bit), ALIGN = 1; §18.7.4 p.592 */
    R32(ADC_SQR1) = SQR1(0u, 5u, 0u, 0u);                /* S: L = 0, SQ1 = 5; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE906);
    OUT[W_I_RES6_LEFT_CH5] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE907);
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: back to 12-bit, right aligned; §18.7.4 p.592 */

    /* i3. calibration factor written while ADEN = 1 and ADSTART = 0 (§18.4.8 p.514, §18.7.22 p.608) */
    {
        uint32_t f = calS ^ 1u;
        R32(ADC_CALFACT) = f;                            /* S: CALFACT_S written with ADEN = 1, ADSTART = 0; §18.4.8 p.514-515, §18.7.22 p.608 */
        OUT[W_I_CALFACT_WRITTEN] = f;
        OUT[W_I_CALFACT_READBACK_EQ] = ((R32(ADC_CALFACT) & 0x7Fu) == f) ? 1u : 0u;
        R32(ADC_CALFACT) = calS;                         /* S: restore the calibrated factor; §18.4.8 p.515 */
    }

    /* i4. auto-delayed mode (AUTDLY = 1, CONT = 1): a new conversion starts only after DR is read or EOC cleared (§18.4.28 p.547-548) */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_CONT | CFGR_AUTDLY; /* S: CONT = 1, AUTDLY = 1; §18.7.4 p.591 */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §18.7.11 p.599-600 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE908);
    delay(ABSENT);
    OUT[W_I_AUTDLY_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_AUTDLY_DATA0_CH1] = R32(ADC_DR);
    wait_set(ADC_ISR, ISR_EOC, 0xE909);
    OUT[W_I_AUTDLY_DATA1_CH3] = R32(ADC_DR);
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP; §18.4.17 p.522 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE90A);
    }
    (void)R32(ADC_DR);

    /* i5. offset 1 (1000) subtracted from the raw 12-bit data of one channel; the result is signed (Fig.97 p.543) */
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: CONT = 0, AUTDLY = 0; §18.7.4 p.591 */
    R32(ADC_OFR1) = OFR_EN | OFR_CH(3) | 1000u;          /* S: OFFSET_EN = 1, OFFSET_CH = 3, OFFSET = 1000 (ADSTART = 0); §18.4.26 p.541-542, §18.7.17 p.605 */
    OUT[W_I_OFFSET_CH3] = one(3u, 0xE90B) & 0xFFFFu;       /* DR bits 31:16 are reserved: masked */
    R32(ADC_OFR1) = OFR_EN | OFR_CH(1) | 1000u;          /* S: the same on channel 1, result negative; §18.4.26 p.541-542, §18.7.17 p.605 */
    OUT[W_I_OFFSET_NEG_CH1] = one(1u, 0xE90D) & 0xFFFFu;
    R32(ADC_OFR1) = 0u;                                  /* S: offset 1 off; §18.7.17 p.605 */

    /* i6. ADEN cannot be set during four ADC clock cycles after ADCAL clears (§18.4.9 p.516 caution).
           ADC clock made slow (SYSCLK/256) so that the window is about 1000 CPU cycles. */
    stop_disable(0xE90F);
    R32(ADC123_CCR) = (R32(ADC123_CCR) & ~(0xFu << 18)) | (0xBu << 18); /* S: PRESC = 1011, /256, ADCs disabled; §18.8.2 p.611 */
    cr_cmd(CR_ADCAL);                                    /* S: calibration with ADEN = 0; §18.4.8 p.514 */
    wait_clr(ADC_CR, CR_ADCAL, 0xE911);
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: clear ADRDY; §18.4.9 p.516 */
    cr_cmd(CR_ADEN);                                     /* S: ADEN at once after ADCAL = 0 (within the 4-cycle window); §18.4.9 p.516 caution */
    OUT[W_I_ADEN_RIGHT_AFTER_CAL] = R32(ADC_CR) & CR_ADEN;
    OUT[W_I_ADRDY_RIGHT_AFTER_CAL] = appears(ADC_ISR, ISR_ADRDY);
    if (R32(ADC_CR) & CR_ADEN) stop_disable(0xE912);

    /* i7. synchronous clock: CKMODE = 10 (HCLK/2) needs no ADCSEL clock; ADCSEL = 00 selects none (§18.4.3 p.507) */
    R32(RCC_CCIPR) &= ~(3u << 28);                       /* S: ADCSEL = 00, no clock selected (ADC disabled); §6.4.28 p.271, §18.4.10 p.517 */
    R32(ADC123_CCR) = (R32(ADC123_CCR) & ~((3u << 16) | (0xFu << 18))) | (2u << 16); /* S: CKMODE = 10, HCLK/2, PRESC = 0, ADCs disabled; §18.8.2 p.611 */
    enable(0xE914);
    OUT[W_I_SYNC_CLOCK_CH5] = one(5u, 0xE915);

    /* i8. PA0 disconnected in GPIOA_ASCR: the RM asks for the bit but does not say what the ADC then reads (§8.5.12 p.313) */
    R32(GPIOA_ASCR) &= ~(1u << 0);                       /* S: ASC0 = 0, analog switch to the ADC input open; §8.5.12 p.313 */
    OUT[W_I_ASCR_OPEN_CH5] = one(5u, 0xE917);
    R32(GPIOA_ASCR) |= (1u << 0);                        /* S: ASC0 = 1 again; §8.5.12 p.313 */
    OUT[W_I_ASCR_CLOSED_CH5] = one(5u, 0xE919);
    stop_disable(0xE91B);

    /* i9. writing DEEPPWD = 1 clears ADVREGEN (§18.4.6 p.512 note) */
    R32(ADC_CR) = CR_DEEPPWD | CR_ADVREGEN;              /* S: DEEPPWD = 1 with ADC disabled; §18.4.6 p.512, §18.7.3 p.586 */
    OUT[W_I_CR_AFTER_DEEPPWD] = R32(ADC_CR);

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
