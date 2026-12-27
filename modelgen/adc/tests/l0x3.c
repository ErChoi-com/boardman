/* ADC expected-behaviour firmware for STM32L053 / L0x3 (RM0367 Rev 8), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF+ = 3.3 V): ADC_IN1 0.5, ADC_IN3 1.5, ADC_IN5 2.5.
   Pins (device datasheet, not the RM: §14.3.6 Fig.36 p.310 names only ADC_INx): ADC_IN1 = PA1, ADC_IN3 = PA3,
   ADC_IN5 = PA5. The sequence order is set only by SCANDIR (no SQR registers, §14.3.8 p.311), so the
   "5, 1, 3" tests use SCANDIR = 1 and convert 5, 3, 1. */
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
#define W_B_EOCAL 7
#define W_B_CALFACT 8
#define W_B_DR_EQ_CALFACT 9
#define W_B_CALFACT_WRITTEN 10
#define W_B_CALFACT_READBACK_EQ 11
#define W_C_ADRDY 12
#define W_C_ADEN 13
#define W_D_EOC 14
#define W_D_EOS 15
#define W_D_ADSTART_AFTER 16
#define W_D_DATA_CH5 17
#define W_D_EOC_AFTER_READ 18
#define W_D_EOS_AFTER_READ 19
#define W_D_EOS_AFTER_W1 20
#define W_E_DATA0_CH5 21
#define W_E_EOC0_AFTER_READ 22
#define W_E_DATA1_CH3 23
#define W_E_EOC1_AFTER_READ 24
#define W_E_DATA2_CH1 25
#define W_E_EOC2_AFTER_READ 26
#define W_E_EOS 27
#define W_E_OVR 28
#define W_E_EOC_AFTER_W1 29
#define W_E_DATA_AFTER_W1_CH1 30
#define W_F_TCIF1 31
#define W_F_CNDTR 32
#define W_F_BUF0_CH5 33
#define W_F_BUF1_CH3 34
#define W_F_BUF2_CH1 35
#define W_F_OVR 36
#define W_G_OVR 37
#define W_G_EOC 38
#define W_G_DR_OVRMOD0 39
#define W_H_ADSTP_ADSTART_AFTER 40
#define W_H_ADEN_AFTER_ADSTP 41
#define W_H_CR_AFTER_ADDIS 42
#define W_H_ADRDY_AFTER_ADDIS 43
#define W_I_FORWARD0_CH1 44
#define W_I_FORWARD1_CH3 45
#define W_I_FORWARD2_CH5 46
#define W_I_RES8_CH3 47
#define W_I_RES6_LEFT_CH5 48
#define W_I_OVR_OVRMOD1 49
#define W_I_DR_OVRMOD1 50
#define W_I_WAIT_OVR 51
#define W_I_WAIT_DATA0_CH1 52
#define W_I_WAIT_DATA1_CH3 53
#define W_I_AUTOFF_ADRDY 54
#define W_I_AUTOFF_DATA_CH5 55
#define W_I_CR_AFTER_ADVREGEN0 56
#define W_I_CR_AFTER_ADEN 57
#define N_WORDS 58
/* END WORDS */

/* Addresses: RM0367 Table 3 (peripheral register boundary addresses) p.60-61; offsets from each register's section. */
#define RCC          0x40021000u
#define RCC_IOPENR   (RCC + 0x2Cu)
#define RCC_AHBENR   (RCC + 0x30u)
#define RCC_APB2ENR  (RCC + 0x34u)
#define GPIOA_MODER  0x50000000u
#define ADC          0x40012400u
#define ADC_ISR      (ADC + 0x00u)
#define ADC_CR       (ADC + 0x08u)
#define ADC_CFGR1    (ADC + 0x0Cu)
#define ADC_CFGR2    (ADC + 0x10u)
#define ADC_SMPR     (ADC + 0x14u)
#define ADC_CHSELR   (ADC + 0x28u)
#define ADC_DR       (ADC + 0x40u)
#define ADC_CALFACT  (ADC + 0xB4u)
#define ADC_CCR      (ADC + 0x308u)
#define DMA1         0x40020000u
#define DMA_ISR      (DMA1 + 0x00u)
#define DMA_IFCR     (DMA1 + 0x04u)
#define DMA_CCR1     (DMA1 + 0x08u)
#define DMA_CNDTR1   (DMA1 + 0x0Cu)
#define DMA_CPAR1    (DMA1 + 0x10u)
#define DMA_CMAR1    (DMA1 + 0x14u)
#define DMA_CSELR    (DMA1 + 0xA8u)

#define ISR_ADRDY (1u << 0)
#define ISR_EOC   (1u << 2)
#define ISR_EOS   (1u << 3)
#define ISR_OVR   (1u << 4)
#define ISR_EOCAL (1u << 11)
#define ISR_CONV  0x1Eu              /* EOSMP, EOC, EOS, OVR */
#define CR_ADEN   (1u << 0)
#define CR_ADDIS  (1u << 1)
#define CR_ADSTART (1u << 2)
#define CR_ADSTP  (1u << 4)
#define CR_ADVREGEN (1u << 28)
#define CR_ADCAL  (1u << 31)
#define CR_RS     (CR_ADCAL | CR_ADSTP | CR_ADSTART | CR_ADDIS | CR_ADEN)
#define CFGR1_DMAEN (1u << 0)
#define CFGR1_SCANDIR (1u << 2)
#define CFGR1_RES_8 (2u << 3)
#define CFGR1_RES_6 (3u << 3)
#define CFGR1_ALIGN (1u << 5)
#define CFGR1_OVRMOD (1u << 12)
#define CFGR1_CONT (1u << 13)
#define CFGR1_WAIT (1u << 14)
#define CFGR1_AUTOFF (1u << 15)
#define CH(n) (1u << (n))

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
static void cr_cmd(uint32_t bit)
{
    R32(ADC_CR) = (R32(ADC_CR) & ~CR_RS) | bit;          /* S: ADC_CR command bits (rs), one at a time; §14.12.3 p.339-340 */
}
/* ADC_CFGR1 is written only with ADEN = 0 (§14.3.7 p.311, §14.12.4 p.341) */
static void cfgr1(uint32_t v)
{
    R32(ADC_CFGR1) = v;                                  /* S: ADC_CFGR1 with ADEN = 0; §14.3.7 p.311, §14.12.4 p.341-344 */
}
static void chselr(uint32_t v)
{
    R32(ADC_CHSELR) = v;                                 /* S: ADC_CHSELR (ADSTART = 0); §14.3.8 p.311, §14.12.8 p.347-348 */
}
static void start(void)
{
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear EOSMP/EOC/EOS/OVR by writing 1; §14.12.1 p.336-337 */
    cr_cmd(CR_ADSTART);                                  /* S: ADSTART (ADEN = 1, ADDIS = 0); §14.3.12 p.313, §14.12.3 p.340 */
}
static void enable(uint32_t code)
{
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 1, clear ADRDY; §14.3.4 p.307 */
    cr_cmd(CR_ADEN);                                     /* S: enable step 2, ADEN; §14.3.4 p.307 */
    wait_set(ADC_ISR, ISR_ADRDY, code);                  /* enable step 3 */
}
static void stop_disable(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: disable step 1, ADSTP; §14.3.4 p.308, §14.3.14 p.315 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    cr_cmd(CR_ADDIS);                                    /* S: disable step 2, ADDIS; §14.3.4 p.308 */
    wait_clr(ADC_CR, CR_ADEN, code + 1);                 /* disable step 3 */
}
/* convert the configured three-channel sequence, polling EOC, into OUT[w], OUT[w+1], OUT[w+2] */
static void read3(int w, uint32_t code)
{
    start();
    for (int i = 0; i < 3; i++) {
        wait_set(ADC_ISR, ISR_EOC, code + i);
        OUT[w + i] = R32(ADC_DR);
    }
    wait_clr(ADC_CR, CR_ADSTART, code + 3);
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* clocks: MSI (2.1 MHz) is SYSCLK after reset (§7.2.3 p.180); ADC clocked from PCLK/2 (CKMODE = 01), LFMEN = 1 */
    R32(RCC_IOPENR) |= (1u << 0);                        /* S: IOPAEN; §7.3.12 p.204 */
    R32(RCC_AHBENR) |= (1u << 0);                        /* S: DMAEN; §7.3.13 p.205-206 */
    R32(RCC_APB2ENR) |= (1u << 9);                       /* S: ADCEN; §7.3.14 p.207 */
    R32(GPIOA_MODER) |= (3u << 2) | (3u << 6) | (3u << 10); /* S: PA1, PA3, PA5 analog (11, also the reset state); §9.4.1 p.246, §9.3.12 p.245 */
    R32(ADC_CFGR2) = 1u << 30;                           /* S: CKMODE = 01, PCLK/2 (ADEN = 0); §14.3.5 p.308-309, §14.12.5 p.345 */
    R32(ADC_CCR) |= (1u << 25);                          /* S: LFMEN = 1, mandatory below 3.5 MHz ADC clock (ADSTART = 0); §14.3.5 p.309, §14.12.11 p.349 */

    /* a. power-up: the regulator start-up is managed by hardware (§14.3.2 p.304); first way of enabling it: ADVREGEN = 1 */
    OUT[W_A_CR_RESET] = R32(ADC_CR);
    R32(ADC_CR) = CR_ADVREGEN;                           /* S: ADVREG enable sequence, ADVREGEN = 1 (ADEN = 0); §14.3.2 p.305, §14.12.3 p.339 */
    OUT[W_A_CR_AFTER_REGULATOR] = R32(ADC_CR);

    /* b. calibration (ADEN = 0, DMAEN = 0) */
    R32(ADC_ISR) = ISR_EOCAL;                            /* S: clear EOCAL by writing 1; §14.12.1 p.336 */
    cr_cmd(CR_ADCAL);                                    /* S: procedure steps 1-2; §14.3.3 p.306 */
    wait_set(ADC_ISR, ISR_EOCAL, 0xE201);                /* step 3: EOCAL ... */
    wait_clr(ADC_CR, CR_ADCAL, 0xE202);                  /* ... then ADCAL = 0 before ADEN (p.306) */
    OUT[W_B_CR_AFTER_CAL] = R32(ADC_CR);
    OUT[W_B_EOCAL] = (R32(ADC_ISR) >> 11) & 1u;
    uint32_t f = R32(ADC_CALFACT) & 0x7Fu;               /* step 4: factor in CALFACT[6:0] and DR[6:0] */
    OUT[W_B_CALFACT] = f;
    OUT[W_B_DR_EQ_CALFACT] = ((R32(ADC_DR) & 0x7Fu) == f) ? 1u : 0u;
    R32(ADC_ISR) = ISR_EOCAL;                            /* S: clear EOCAL by writing 1; §14.12.1 p.336 */

    /* c. configuration with ADEN = 0, then enable and ADRDY */
    cfgr1(0u);                                           /* 12-bit, right aligned, single, SCANDIR = 0, OVRMOD = 0, no DMA */
    R32(ADC_SMPR) = 7u;                                  /* S: SMP = 111, 160.5 cycles (ADSTART = 0); §14.12.6 p.346 */
    chselr(CH(5));
    enable(0xE301);
    OUT[W_C_ADRDY] = R32(ADC_ISR) & ISR_ADRDY;
    OUT[W_C_ADEN] = R32(ADC_CR) & CR_ADEN;
    /* b, continued: calibration factor forcing, allowed only with ADEN = 1 and ADSTART = 0 (§14.3.3 p.306-307) */
    {
        uint32_t g = (f == 0x7Fu) ? 0x7Eu : f + 1u;
        R32(ADC_CALFACT) = g;                            /* S: forcing procedure step 2; §14.3.3 p.307, §14.12.10 p.348-349 */
        OUT[W_B_CALFACT_WRITTEN] = g;
        OUT[W_B_CALFACT_READBACK_EQ] = ((R32(ADC_CALFACT) & 0x7Fu) == g) ? 1u : 0u;
        R32(ADC_CALFACT) = f;                            /* S: restore the calibrated factor (ADEN = 1, ADSTART = 0); §14.3.3 p.307 */
    }

    /* d. one conversion of channel 5 */
    start();
    wait_set(ADC_ISR, ISR_EOS, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_D_ADSTART_AFTER] = (R32(ADC_CR) >> 2) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS_AFTER_READ] = (R32(ADC_ISR) >> 3) & 1u;
    R32(ADC_ISR) = ISR_EOS;                              /* S: EOS cleared by writing 1; §14.4.4 p.317 */
    OUT[W_D_EOS_AFTER_W1] = (R32(ADC_ISR) >> 3) & 1u;

    /* e. channels 1, 3, 5 with SCANDIR = 1 (order 5, 3, 1), polled on EOC, which reading DR clears */
    stop_disable(0xE501);
    cfgr1(CFGR1_SCANDIR);
    chselr(CH(1) | CH(3) | CH(5));
    enable(0xE503);
    start();
    for (int i = 0; i < 3; i++) {
        wait_set(ADC_ISR, ISR_EOC, 0xE504 + i);
        OUT[W_E_DATA0_CH5 + 2 * i] = R32(ADC_DR);
        OUT[W_E_EOC0_AFTER_READ + 2 * i] = (R32(ADC_ISR) >> 2) & 1u;
    }
    wait_set(ADC_ISR, ISR_EOS, 0xE507);
    OUT[W_E_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_E_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    wait_clr(ADC_CR, CR_ADSTART, 0xE508);
    chselr(CH(1));
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE509);
    R32(ADC_ISR) = ISR_EOC;                              /* S: EOC cleared by writing 1; §14.4.3 p.317 */
    OUT[W_E_EOC_AFTER_W1] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_E_DATA_AFTER_W1_CH1] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE50A);

    /* f. the same sequence by DMA1 channel 1, request C1S = 0000 (ADC, Table 51 p.266); DMAEN after calibration (§14.5.5 p.321) */
    stop_disable(0xE601);
    cfgr1(CFGR1_SCANDIR | CFGR1_DMAEN);                  /* DMAEN = 1, DMACFG = 0 (one shot) */
    chselr(CH(1) | CH(3) | CH(5));
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(DMA_CCR1) = 0;                                   /* S: channel off while configured; §11.6.3 p.282 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear channel 1 flags; §11.6.2 p.278-279 */
    R32(DMA_CSELR) &= ~0xFu;                             /* S: C1S = 0000, ADC request on channel 1; §11.3.2 Table 51 p.266, §11.6.7 p.285 */
    R32(DMA_CPAR1) = ADC_DR;                             /* S: procedure step 1; §11.4.4 p.271, §11.6.5 p.283 */
    R32(DMA_CMAR1) = (uint32_t)BUF;                      /* S: step 2; §11.4.4 p.271, §11.6.6 p.283 */
    R32(DMA_CNDTR1) = 3;                                 /* S: step 3; §11.4.4 p.271, §11.6.4 p.282 */
    R32(DMA_CCR1) = (2u << 10) | (2u << 8) | (1u << 7);  /* S: steps 4-5: MSIZE 32, PSIZE 32, MINC, read from peripheral; §11.6.3 p.280-281 */
    R32(DMA_CCR1) |= 1u;                                 /* S: step 6, EN; §11.4.4 p.271, §11.6.3 p.282 */
    enable(0xE603);
    start();
    wait_set(DMA_ISR, 1u << 1, 0xE604);
    OUT[W_F_TCIF1] = (R32(DMA_ISR) >> 1) & 1u;
    OUT[W_F_CNDTR] = R32(DMA_CNDTR1);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§14.12.9 p.348): masked */
    OUT[W_F_BUF1_CH3] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH1] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    stop_disable(0xE605);
    R32(DMA_CCR1) = 0;                                   /* S: channel off; §11.6.3 p.282 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear flags; §11.6.2 p.278-279 */
    cfgr1(0u);                                           /* DMAEN = 0, SCANDIR = 0 */
    chselr(CH(1) | CH(3));                               /* channel 1 then 3 */
    enable(0xE607);
    (void)R32(ADC_DR);

    /* g. overrun, OVRMOD = 0: channels 1 then 3, DR not read; DR keeps the old data (§14.5.2 p.320) */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE701);
    OUT[W_G_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_G_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_G_DR_OVRMOD0] = R32(ADC_DR);
    delay(ABSENT);
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §14.3.14 p.315 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE702);
    }
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear OVR etc. by writing 1; §14.12.1 p.336 */

    /* h. stop: continuous conversions stopped with ADSTP, then ADDIS */
    stop_disable(0xE801);
    cfgr1(CFGR1_CONT);                                   /* CONT = 1 */
    chselr(CH(3));
    enable(0xE803);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE804);
    cr_cmd(CR_ADSTP);                                    /* S: ADSTP; §14.3.14 p.315, §14.12.3 p.339 */
    wait_clr(ADC_CR, CR_ADSTP | CR_ADSTART, 0xE805);
    OUT[W_H_ADSTP_ADSTART_AFTER] = R32(ADC_CR) & (CR_ADSTP | CR_ADSTART);
    OUT[W_H_ADEN_AFTER_ADSTP] = R32(ADC_CR) & CR_ADEN;
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags; §14.12.1 p.336 */
    cr_cmd(CR_ADDIS);                                    /* S: ADDIS (ADEN = 1, ADSTART = 0); §14.3.4 p.308, §14.12.3 p.340 */
    wait_clr(ADC_CR, CR_ADEN, 0xE806);
    OUT[W_H_CR_AFTER_ADDIS] = R32(ADC_CR);
    OUT[W_H_ADRDY_AFTER_ADDIS] = R32(ADC_ISR) & ISR_ADRDY;

    /* i1. SCANDIR = 0: lowest channel first (§14.3.8 p.311) */
    cfgr1(0u);
    chselr(CH(1) | CH(3) | CH(5));
    enable(0xE901);
    read3(W_I_FORWARD0_CH1, 0xE902);
    stop_disable(0xE906);

    /* i2. resolution in CFGR1 bits 4:3, written only with ADEN = 0 (§14.4.2 p.316); data format per Fig.44 p.320 */
    cfgr1(CFGR1_RES_8);
    chselr(CH(3));
    enable(0xE908);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE909);
    OUT[W_I_RES8_CH3] = R32(ADC_DR);
    stop_disable(0xE90A);
    cfgr1(CFGR1_RES_6 | CFGR1_ALIGN);
    chselr(CH(5));
    enable(0xE90C);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE90D);
    OUT[W_I_RES6_LEFT_CH5] = R32(ADC_DR);
    stop_disable(0xE90E);

    /* i3. overrun with OVRMOD = 1: DR holds the newest data (§14.5.2 p.320, §14.12.4 p.342) */
    cfgr1(CFGR1_OVRMOD);                                 /* 12-bit, right, upward */
    chselr(CH(1) | CH(3));
    enable(0xE910);
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE911);
    OUT[W_I_OVR_OVRMOD1] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_DR_OVRMOD1] = R32(ADC_DR);
    delay(ABSENT);
    stop_disable(0xE912);

    /* i4. wait mode (WAIT = 1, CONT = 1): a new conversion starts only after DR is read or EOC is cleared (§14.6.1 p.323) */
    cfgr1(CFGR1_WAIT | CFGR1_CONT);
    chselr(CH(1) | CH(3));
    enable(0xE914);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE915);
    delay(ABSENT);
    OUT[W_I_WAIT_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_WAIT_DATA0_CH1] = R32(ADC_DR);
    wait_set(ADC_ISR, ISR_EOC, 0xE916);
    OUT[W_I_WAIT_DATA1_CH3] = R32(ADC_DR);
    stop_disable(0xE917);
    (void)R32(ADC_DR);

    /* i5. auto-off (AUTOFF = 1): ADRDY is not set, conversions still run (§14.3.4 note p.308, §14.6.2 p.324) */
    cfgr1(CFGR1_AUTOFF);
    chselr(CH(5));
    R32(ADC_ISR) = ISR_ADRDY | ISR_CONV;                 /* S: clear ADRDY and conversion flags; §14.12.1 p.336-337 */
    cr_cmd(CR_ADEN);                                     /* S: ADEN with AUTOFF = 1; §14.3.4 p.307-308 */
    OUT[W_I_AUTOFF_ADRDY] = appears(ADC_ISR, ISR_ADRDY);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE919);
    OUT[W_I_AUTOFF_DATA_CH5] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE91A);
    stop_disable(0xE91B);

    /* i6. ADVREGEN cleared with the ADC disabled, then set again by hardware when ADEN is set (§14.3.2 p.305, §14.3.4 p.307) */
    cfgr1(0u);
    R32(ADC_CR) = 0u;                                    /* S: ADVREG disable sequence, ADVREGEN = 0 with ADEN = 0; §14.3.2 p.305 */
    OUT[W_I_CR_AFTER_ADVREGEN0] = R32(ADC_CR);
    enable(0xE91D);
    OUT[W_I_CR_AFTER_ADEN] = R32(ADC_CR);
    stop_disable(0xE91E);

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
