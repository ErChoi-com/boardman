/* ADC expected-behaviour firmware for STM32G071 (RM0444 Rev 6), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF+ = 3.3 V): ADC_IN1 0.5, ADC_IN3 1.5, ADC_IN5 2.5.
   Pins (device datasheet, not the RM): ADC_IN1 = PA1, ADC_IN3 = PA3, ADC_IN5 = PA5. */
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
#define W_C_CCRDY_MODE 12
#define W_C_CCRDY_CHSELR 13
#define W_C_ADRDY 14
#define W_C_ADEN 15
#define W_D_EOC 16
#define W_D_EOS 17
#define W_D_ADSTART_AFTER 18
#define W_D_DATA_CH5 19
#define W_D_EOC_AFTER_READ 20
#define W_D_EOS_AFTER_READ 21
#define W_D_EOS_AFTER_W1 22
#define W_E_DATA0_CH5 23
#define W_E_EOC0_AFTER_READ 24
#define W_E_DATA1_CH1 25
#define W_E_EOC1_AFTER_READ 26
#define W_E_DATA2_CH3 27
#define W_E_EOC2_AFTER_READ 28
#define W_E_EOS 29
#define W_E_OVR 30
#define W_E_EOC_AFTER_W1 31
#define W_E_DATA_AFTER_W1_CH1 32
#define W_F_TCIF1 33
#define W_F_CNDTR 34
#define W_F_BUF0_CH5 35
#define W_F_BUF1_CH1 36
#define W_F_BUF2_CH3 37
#define W_F_OVR 38
#define W_G_OVR 39
#define W_G_EOC 40
#define W_G_DR_OVRMOD0 41
#define W_H_ADSTP_ADSTART_AFTER 42
#define W_H_ADEN_AFTER_ADSTP 43
#define W_H_CR_AFTER_ADDIS 44
#define W_H_ADRDY_AFTER_ADDIS 45
#define W_I_BACKWARD0_CH5 46
#define W_I_BACKWARD1_CH3 47
#define W_I_BACKWARD2_CH1 48
#define W_I_FORWARD0_CH1 49
#define W_I_FORWARD1_CH3 50
#define W_I_FORWARD2_CH5 51
#define W_I_RES8_CH3 52
#define W_I_RES6_LEFT_CH5 53
#define W_I_OVR_OVRMOD1 54
#define W_I_DR_OVRMOD1 55
#define W_I_WAIT_OVR 56
#define W_I_WAIT_DATA0_CH1 57
#define W_I_WAIT_DATA1_CH3 58
#define W_I_AUTOFF_ADRDY 59
#define W_I_AUTOFF_DATA_CH5 60
#define W_I_DISC_EOS_AFTER_1ST 61
#define W_I_DISC_ADSTART_AFTER_1ST 62
#define W_I_DISC_DATA0_CH5 63
#define W_I_DISC_EOS_AFTER_2ND 64
#define W_I_DISC_DATA1_CH1 65
#define W_I_SCANDIR_IGNORED0_CH1 66
#define W_I_SCANDIR_IGNORED1_CH5 67
#define W_I_SEQ_END_EOC_AGAIN 68
#define W_I_CR_AFTER_ADVREGEN0 69
#define W_I_CALFACT_KEPT 70
#define W_I_AFTER_REGULATOR_CH3 71
#define N_WORDS 72
/* END WORDS */

/* Addresses: RM0444 Table 6 (peripheral register boundary addresses) p.64-65; offsets from each register's section. */
#define RCC          0x40021000u
#define RCC_IOPENR   (RCC + 0x34u)
#define RCC_AHBENR   (RCC + 0x38u)
#define RCC_APBENR2  (RCC + 0x40u)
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
#define ISR_EOCAL (1u << 11)
#define ISR_CCRDY (1u << 13)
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
#define CFGR1_DISCEN (1u << 16)
#define CFGR1_CHSELRMOD (1u << 21)
/* CHSELRMOD = 1 sequence: SQ1..SQ3, the rest 1111 (end of sequence) */
#define SEQ1(a) (0xFFFFFFF0u | (a))
#define SEQ2(a, b) (0xFFFFFF00u | (a) | ((b) << 4))
#define SEQ3(a, b, c) (0xFFFFF000u | (a) | ((b) << 4) | ((c) << 8))
#define VREG_DELAY 20000u    /* tADCVREG_STUP is a datasheet value; this is far longer at 16 MHz */
#define POSTCAL_DELAY 1000u  /* RM0444 gives no waiting time between ADCAL = 0 and ADEN (§15.3.4 p.347, §15.12.3 p.384); kept as a margin */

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
    R32(ADC_CR) = (R32(ADC_CR) & ~CR_RS) | bit;          /* S: ADC_CR command bits (rs), one at a time; §15.12.3 p.382-384 */
}
/* channel configuration: clear CCRDY, write, wait CCRDY (§15.3.8 p.353, §15.12.1 p.379) */
static uint32_t chselr(uint32_t v, uint32_t code)
{
    R32(ADC_ISR) = ISR_CCRDY;                            /* S: clear CCRDY before a new channel configuration; §15.12.1 p.379 */
    R32(ADC_CHSELR) = v;                                 /* S: ADC_CHSELR (ADSTART = 0); §15.12.9-10 p.390-393 */
    return wait_set(ADC_ISR, ISR_CCRDY, code) ? 1u : 0u;
}
/* ADC_CFGR1 is written only with ADEN = 0 (§15.12.4 p.384); a CHSELRMOD or SCANDIR change needs CCRDY too */
static uint32_t cfgr1(uint32_t v, uint32_t code)
{
    uint32_t chg = (R32(ADC_CFGR1) ^ v) & (CFGR1_CHSELRMOD | CFGR1_SCANDIR);
    if (chg) R32(ADC_ISR) = ISR_CCRDY;                   /* S: clear CCRDY before changing CHSELRMOD/SCANDIR; §15.12.1 p.379 */
    R32(ADC_CFGR1) = v;                                  /* S: ADC_CFGR1 with ADEN = 0; §15.3.7 p.352, §15.12.4 p.384-387 */
    if (!chg) return 1u;
    return wait_set(ADC_ISR, ISR_CCRDY, code) ? 1u : 0u;
}
static void start(void)
{
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear EOSMP/EOC/EOS/OVR by writing 1; §15.12.1 p.379-380 */
    cr_cmd(CR_ADSTART);                                  /* S: ADSTART (ADEN = 1, ADDIS = 0, CCRDY seen); §15.3.12 p.355, §15.12.3 p.383 */
}
static void enable(uint32_t code)
{
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 1, clear ADRDY; §15.3.4 p.347 */
    cr_cmd(CR_ADEN);                                     /* S: enable step 2, ADEN; §15.3.4 p.347 */
    wait_set(ADC_ISR, ISR_ADRDY, code);                  /* enable step 3 */
}
static void stop_disable(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: disable step 1, ADSTP; §15.3.4 p.348, §15.3.14 p.357 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    cr_cmd(CR_ADDIS);                                    /* S: disable step 2, ADDIS; §15.3.4 p.348 */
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

    /* clocks: after reset SYSCLK = HSISYS (HSI16/1); ADC clocked from PCLK/2 (CKMODE = 01) */
    R32(RCC_IOPENR) |= (1u << 0);                        /* S: GPIOAEN; §5.4.13 p.192-193 */
    R32(RCC_AHBENR) |= (1u << 0);                        /* S: DMA1EN (DMA1 and DMAMUX); §5.4.14 p.193-194 */
    R32(RCC_APBENR2) |= (1u << 20);                      /* S: ADCEN; §5.4.16 p.198 */
    R32(GPIOA_MODER) |= (3u << 2) | (3u << 6) | (3u << 10); /* S: PA1, PA3, PA5 analog (11); §7.5.1 p.238-239, §7.3.1 p.230 */
    R32(ADC_CFGR2) = 1u << 30;                           /* S: CKMODE = 01, PCLK/2 (ADEN = 0); §15.3.5 p.349-350, §15.12.5 p.387 */

    /* a. power-up: regulator, then tADCVREG_STUP (no flag) */
    OUT[W_A_CR_RESET] = R32(ADC_CR);
    R32(ADC_CR) = CR_ADVREGEN;                           /* S: ADVREGEN = 1; §15.3.2 p.344-345 */
    delay(VREG_DELAY);                                   /* tADCVREG_STUP: datasheet value, managed by software */
    OUT[W_A_CR_AFTER_REGULATOR] = R32(ADC_CR);

    /* b. calibration (ADEN = 0, AUTOFF = 0, ADVREGEN = 1, DMAEN = 0) */
    R32(ADC_ISR) = ISR_EOCAL;                            /* S: clear EOCAL; §15.12.1 p.379 */
    cr_cmd(CR_ADCAL);                                    /* S: procedure steps 1-2; §15.3.3 p.346 */
    wait_clr(ADC_CR, CR_ADCAL, 0xE201);                  /* step 3 */
    OUT[W_B_CR_AFTER_CAL] = R32(ADC_CR);
    OUT[W_B_EOCAL] = (R32(ADC_ISR) >> 11) & 1u;
    uint32_t f = R32(ADC_CALFACT) & 0x7Fu;               /* step 4: calibration factor minus one */
    OUT[W_B_CALFACT] = f;
    OUT[W_B_DR_EQ_CALFACT] = ((R32(ADC_DR) & 0x7Fu) == f) ? 1u : 0u;
    R32(ADC_ISR) = ISR_EOCAL;                            /* S: clear EOCAL by writing 1; §15.12.1 p.379 */

    /* c. configuration with ADEN = 0, then enable and ADRDY */
    OUT[W_C_CCRDY_MODE] = cfgr1(CFGR1_CHSELRMOD, 0xE301); /* fully configurable sequencer, 12-bit, right, single, OVRMOD = 0 */
    OUT[W_C_CCRDY_CHSELR] = chselr(SEQ1(5u), 0xE302);
    R32(ADC_SMPR) = 7u;                                  /* S: SMP1 = 160.5 cycles, SMPSELx = 0; §15.12.6 p.389 */
    delay(POSTCAL_DELAY);
    enable(0xE303);
    OUT[W_C_ADRDY] = R32(ADC_ISR) & ISR_ADRDY;
    OUT[W_C_ADEN] = R32(ADC_CR) & CR_ADEN;
    /* b, continued: write back factor + 1, allowed only with ADEN = 1 and ADSTART = 0 (§15.3.3 p.346, §15.12.15 p.395) */
    {
        uint32_t g = (f + 1u > 0x7Fu) ? 0x7Fu : f + 1u;
        R32(ADC_CALFACT) = g;                            /* S: procedure step 4 and note (cap 0x7F); §15.3.3 p.346, §15.12.15 p.395 */
        OUT[W_B_CALFACT_WRITTEN] = g;
        OUT[W_B_CALFACT_READBACK_EQ] = ((R32(ADC_CALFACT) & 0x7Fu) == g) ? 1u : 0u;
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
    R32(ADC_ISR) = ISR_EOS;                              /* S: EOS cleared by writing 1; §15.4.4 p.359, §15.12.1 p.380 */
    OUT[W_D_EOS_AFTER_W1] = (R32(ADC_ISR) >> 3) & 1u;

    /* e. sequence 5, 1, 3 (CHSELRMOD = 1), polled on EOC, which reading DR clears */
    chselr(SEQ3(5u, 1u, 3u), 0xE501);
    start();
    for (int i = 0; i < 3; i++) {
        wait_set(ADC_ISR, ISR_EOC, 0xE502 + i);
        OUT[W_E_DATA0_CH5 + 2 * i] = R32(ADC_DR);
        OUT[W_E_EOC0_AFTER_READ + 2 * i] = (R32(ADC_ISR) >> 2) & 1u;
    }
    wait_set(ADC_ISR, ISR_EOS, 0xE505);
    OUT[W_E_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_E_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    wait_clr(ADC_CR, CR_ADSTART, 0xE506);
    chselr(SEQ1(1u), 0xE507);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE508);
    R32(ADC_ISR) = ISR_EOC;                              /* S: EOC cleared by writing 1; §15.4.3 p.359 */
    OUT[W_E_EOC_AFTER_W1] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_E_DATA_AFTER_W1_CH1] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE509);

    /* f. sequence 5, 1, 3 by DMA1 channel 1 through DMAMUX channel 0 (request 5 = ADC).
          DMAEN lives in CFGR1, so the ADC is disabled to set it (§15.12.4 p.384), after calibration (§15.5.5 p.364). */
    stop_disable(0xE601);
    cfgr1(CFGR1_CHSELRMOD | CFGR1_DMAEN, 0xE603);        /* DMAEN = 1, DMACFG = 0 (one shot) */
    chselr(SEQ3(5u, 1u, 3u), 0xE604);
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(DMA_CCR1) = 0;                                   /* S: channel off while configured; §10.6.3 p.289-291 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear channel 1 flags; §10.6.2 p.287-288 */
    R32(DMA_CPAR1) = ADC_DR;                             /* S: step 1; §10.4.5 p.280 */
    R32(DMA_CMAR1) = (uint32_t)BUF;                      /* S: step 2; §10.4.5 p.280 */
    R32(DMA_CNDTR1) = 3;                                 /* S: step 3; §10.4.5 p.280 */
    R32(DMA_CCR1) = (2u << 10) | (2u << 8) | (1u << 7);  /* S: step 4: MSIZE 32, PSIZE 32, MINC, from peripheral; §10.4.5 p.280, §10.6.3 p.289-291 */
    R32(DMAMUX_C0CR) = 5u;                               /* S: DMAREQ_ID = 5 (ADC); §11.3.2 p.297 and Table 55 p.298, §11.6.1 p.306, procedure §11.4.3 p.301 */
    R32(DMA_CCR1) |= 1u;                                 /* S: EN last; §11.4.3 p.301, §10.4.5 p.280 */
    enable(0xE605);
    start();
    wait_set(DMA_ISR, 1u << 1, 0xE606);
    OUT[W_F_TCIF1] = (R32(DMA_ISR) >> 1) & 1u;
    OUT[W_F_CNDTR] = R32(DMA_CNDTR1);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§15.12.12 p.394): masked */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    stop_disable(0xE607);
    R32(DMA_CCR1) = 0;                                   /* S: channel off; §10.6.3 p.289-291 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear flags; §10.6.2 p.287-288 */
    cfgr1(CFGR1_CHSELRMOD, 0xE609);                      /* DMAEN = 0 */
    enable(0xE60A);
    (void)R32(ADC_DR);

    /* g. overrun, OVRMOD = 0: channels 1 then 3, DR not read; DR keeps the old data (§15.5.2 p.363) */
    chselr(SEQ2(1u, 3u), 0xE701);
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE702);
    OUT[W_G_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_G_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_G_DR_OVRMOD0] = R32(ADC_DR);
    delay(ABSENT);
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP if still running; §15.3.14 p.357 */
        wait_clr(ADC_CR, CR_ADSTART, 0xE703);
    }
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear OVR etc. by writing 1; §15.12.1 p.380 */

    /* h. stop: continuous conversions stopped with ADSTP, then ADDIS */
    stop_disable(0xE801);
    cfgr1(CFGR1_CHSELRMOD | CFGR1_CONT, 0xE803);         /* CONT = 1 */
    chselr(SEQ1(3u), 0xE804);
    enable(0xE805);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE806);
    cr_cmd(CR_ADSTP);                                    /* S: ADSTP; §15.3.14 p.357, §15.12.3 p.383 */
    wait_clr(ADC_CR, CR_ADSTP | CR_ADSTART, 0xE807);
    OUT[W_H_ADSTP_ADSTART_AFTER] = R32(ADC_CR) & (CR_ADSTP | CR_ADSTART);
    OUT[W_H_ADEN_AFTER_ADSTP] = R32(ADC_CR) & CR_ADEN;
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags; §15.12.1 p.380 */
    cr_cmd(CR_ADDIS);                                    /* S: ADDIS (ADEN = 1, ADSTART = 0); §15.3.4 p.348, §15.12.3 p.384 */
    wait_clr(ADC_CR, CR_ADEN, 0xE808);
    OUT[W_H_CR_AFTER_ADDIS] = R32(ADC_CR);
    OUT[W_H_ADRDY_AFTER_ADDIS] = R32(ADC_ISR) & ISR_ADRDY;

    /* i1. CHSELRMOD = 0: CHSELR is a channel mask and the order is set by SCANDIR (§15.3.8 p.352, §15.12.4 p.386) */
    cfgr1(CFGR1_SCANDIR, 0xE901);                        /* CHSELRMOD = 0, SCANDIR = 1 (backward), CONT = 0 */
    chselr((1u << 1) | (1u << 3) | (1u << 5), 0xE902);   /* CHSEL1, CHSEL3, CHSEL5 */
    enable(0xE903);
    read3(W_I_BACKWARD0_CH5, 0xE904);
    stop_disable(0xE908);
    cfgr1(0u, 0xE90A);                                   /* SCANDIR = 0 (upward) */
    enable(0xE90B);
    read3(W_I_FORWARD0_CH1, 0xE90C);
    stop_disable(0xE910);

    /* i2. resolution in CFGR1 bits 4:3, written only with ADEN = 0 (§15.4.2 p.358); 6-bit left alignment (Fig.44 p.362) */
    cfgr1(CFGR1_RES_8, 0xE912);
    chselr(1u << 3, 0xE913);
    enable(0xE914);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE915);
    OUT[W_I_RES8_CH3] = R32(ADC_DR);
    stop_disable(0xE916);
    cfgr1(CFGR1_RES_6 | CFGR1_ALIGN, 0xE918);
    chselr(1u << 5, 0xE919);
    enable(0xE91A);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE91B);
    OUT[W_I_RES6_LEFT_CH5] = R32(ADC_DR);
    stop_disable(0xE91C);

    /* i3. overrun with OVRMOD = 1: DR holds the newest data (§15.5.2 p.363, §15.12.4 p.386) */
    cfgr1(CFGR1_OVRMOD, 0xE91E);                         /* 12-bit, right, CHSELRMOD = 0, upward */
    chselr((1u << 1) | (1u << 3), 0xE91F);               /* channel 1 then 3 */
    enable(0xE920);
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE921);
    OUT[W_I_OVR_OVRMOD1] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_DR_OVRMOD1] = R32(ADC_DR);
    delay(ABSENT);
    stop_disable(0xE922);

    /* i4. wait mode (WAIT = 1, CONT = 1): a new conversion starts only after DR is read or EOC cleared (§15.6.1 p.365) */
    cfgr1(CFGR1_WAIT | CFGR1_CONT, 0xE924);              /* channels 1 then 3 kept, upward */
    enable(0xE925);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE926);
    delay(ABSENT);
    OUT[W_I_WAIT_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_WAIT_DATA0_CH1] = R32(ADC_DR);
    wait_set(ADC_ISR, ISR_EOC, 0xE927);
    OUT[W_I_WAIT_DATA1_CH3] = R32(ADC_DR);
    stop_disable(0xE928);
    (void)R32(ADC_DR);

    /* i5. auto-off (AUTOFF = 1): ADRDY is not set, conversions still run (§15.3.4 note p.348, §15.6.2 p.366) */
    cfgr1(CFGR1_AUTOFF, 0xE92A);
    chselr(1u << 5, 0xE92B);
    R32(ADC_ISR) = ISR_ADRDY | ISR_CONV;                 /* S: clear ADRDY and conversion flags; §15.12.1 p.380 */
    cr_cmd(CR_ADEN);                                     /* S: ADEN with AUTOFF = 1 (ADSTART needs ADEN = 1, §15.3.7 p.352); §15.3.4 p.347-348 */
    OUT[W_I_AUTOFF_ADRDY] = appears(ADC_ISR, ISR_ADRDY);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE92C);
    OUT[W_I_AUTOFF_DATA_CH5] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE92D);
    stop_disable(0xE92E);

    /* i6. discontinuous mode: one conversion per ADSTART, ADSTART cleared at EOC, EOS only after the last (§15.4.1 p.358) */
    cfgr1(CFGR1_CHSELRMOD | CFGR1_DISCEN, 0xE930);
    chselr(SEQ2(5u, 1u), 0xE931);
    enable(0xE932);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE933);
    OUT[W_I_DISC_EOS_AFTER_1ST] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_I_DISC_ADSTART_AFTER_1ST] = (R32(ADC_CR) >> 2) & 1u;
    OUT[W_I_DISC_DATA0_CH5] = R32(ADC_DR);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE934);
    OUT[W_I_DISC_EOS_AFTER_2ND] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_I_DISC_DATA1_CH1] = R32(ADC_DR);
    stop_disable(0xE935);

    /* i7. CHSELRMOD = 1: SCANDIR has no effect (§15.12.4 p.386), and SQx after the first 1111 are ignored (§15.3.8 p.353) */
    cfgr1(CFGR1_CHSELRMOD | CFGR1_SCANDIR, 0xE937);
    chselr(SEQ2(1u, 5u) & ~(0xFu << 12) & ~(0xFu << 16), 0xE938); /* SQ1 = 1, SQ2 = 5, SQ3 = 1111, SQ4 = SQ5 = 0 (ignored) */
    enable(0xE939);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE93A);
    OUT[W_I_SCANDIR_IGNORED0_CH1] = R32(ADC_DR);
    wait_set(ADC_ISR, ISR_EOC, 0xE93B);
    OUT[W_I_SCANDIR_IGNORED1_CH5] = R32(ADC_DR);
    OUT[W_I_SEQ_END_EOC_AGAIN] = appears(ADC_ISR, ISR_EOC);
    stop_disable(0xE93C);

    /* i8. regulator off and on again: the calibration is kept (§15.3.2 note p.344, disable sequence p.345) */
    cfgr1(0u, 0xE93E);
    f = R32(ADC_CALFACT) & 0x7Fu;
    R32(ADC_CR) = 0u;                                    /* S: ADVREGEN = 0 with ADEN = 0; §15.3.2 p.345, §15.12.3 p.383 */
    OUT[W_I_CR_AFTER_ADVREGEN0] = R32(ADC_CR);
    R32(ADC_CR) = CR_ADVREGEN;                           /* S: ADVREGEN = 1 (needed before ADEN, §15.12.3 p.384); §15.3.2 p.344-345 */
    delay(VREG_DELAY);
    chselr(1u << 3, 0xE93F);
    enable(0xE940);
    OUT[W_I_CALFACT_KEPT] = ((R32(ADC_CALFACT) & 0x7Fu) == f) ? 1u : 0u;
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE941);
    OUT[W_I_AFTER_REGULATOR_CH3] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE942);
    stop_disable(0xE943);

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
