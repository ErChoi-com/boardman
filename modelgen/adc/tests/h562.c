/* ADC1 expected-behaviour firmware for STM32H562 (RM0481 Rev 6), non-secure (TrustZone off), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF+ = 3.3 V): ADC1_IN1 0.5, ADC1_IN3 1.5, ADC1_IN5 2.5 (single-ended).
   Pins (device datasheet; RM0481 §28.4.4 p.1205 names only the ADC inputs): INP1 = PA1, INP3 = PA6, INP5 = PB1. They are in
   analog mode after reset (GPIOA_MODER 0xABFF FFFF, GPIOB_MODER 0xFFFF FEBF, §13.4.1 p.627), so no GPIO write is needed. */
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
#define W_F_TCF 29
#define W_F_BNDT 30
#define W_F_CH_EN_AFTER 31
#define W_F_BUF0_CH5 32
#define W_F_BUF1_CH1 33
#define W_F_BUF2_CH3 34
#define W_F_OVR 35
#define W_G_OVR 36
#define W_G_EOC 37
#define W_G_DR_1ST_CH1 38
#define W_G_DR_2ND_CH3 39
#define W_G_DR_3RD_CH5 40
#define W_H_ADSTP_ADSTART_AFTER 41
#define W_H_ADEN_AFTER_ADSTP 42
#define W_H_CR_AFTER_ADDIS 43
#define W_H_ADRDY_AFTER_ADDIS 44
#define W_I_FIFO_OVR 45
#define W_I_FIFO0_CH5 46
#define W_I_FIFO_EOC_AFTER_1ST_READ 47
#define W_I_FIFO1_CH1 48
#define W_I_FIFO2_CH3 49
#define W_I_OVR_OVRMOD1 50
#define W_I_DR_OVRMOD1 51
#define W_I_RES8_CH3 52
#define W_I_RES6_LEFT_CH5 53
#define W_I_CALFACT_WRITTEN 54
#define W_I_CALFACT_READBACK_EQ 55
#define W_I_AUTDLY_OVR 56
#define W_I_AUTDLY_DATA0_CH1 57
#define W_I_AUTDLY_DATA1_CH3 58
#define W_I_OFFSET_NEG_CH1 59
#define W_I_OFFSET_SAT0_CH1 60
#define W_I_OFFSET_POS_CH1 61
#define W_I_OFFSET_SATFFF_CH5 62
#define W_I_ADEN_RIGHT_AFTER_CAL 63
#define W_I_ADRDY_RIGHT_AFTER_CAL 64
#define W_I_SYNC_CLOCK_CH5 65
#define W_I_CR_AFTER_DEEPPWD 66
#define N_WORDS 67
/* END WORDS */

/* Addresses: RM0481 Table 5 (memory map, STM32H562/563/573, nonsecure addresses) p.134-136; offsets from each register's section. */
#define RCC          0x44020C00u
#define RCC_AHB1ENR  (RCC + 0x88u)
#define RCC_AHB2ENR  (RCC + 0x8Cu)
#define RCC_CCIPR5   (RCC + 0xE8u)
#define ADC1         0x42028000u
#define ADC_ISR      (ADC1 + 0x00u)
#define ADC_CR       (ADC1 + 0x08u)
#define ADC_CFGR     (ADC1 + 0x0Cu)
#define ADC_SMPR1    (ADC1 + 0x14u)
#define ADC_SQR1     (ADC1 + 0x30u)
#define ADC_DR       (ADC1 + 0x40u)
#define ADC_OFR1     (ADC1 + 0x60u)
#define ADC_CALFACT  (ADC1 + 0xB4u)
#define ADC12_CCR    (ADC1 + 0x300u + 0x08u)
#define GPDMA1       0x40020000u
#define C0FCR        (GPDMA1 + 0x5Cu)
#define C0SR         (GPDMA1 + 0x60u)
#define C0CR         (GPDMA1 + 0x64u)
#define C0TR1        (GPDMA1 + 0x90u)
#define C0TR2        (GPDMA1 + 0x94u)
#define C0BR1        (GPDMA1 + 0x98u)
#define C0SAR        (GPDMA1 + 0x9Cu)
#define C0DAR        (GPDMA1 + 0xA0u)
#define C0LLR        (GPDMA1 + 0xCCu)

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
#define CFGR_AUTDLY (1u << 14)
#define CFGR_ALIGN (1u << 15)        /* bit 15 (§28.6.4 p.1288) */
#define OFR_EN (1u << 31)
#define OFR_CH(n) ((uint32_t)(n) << 26)
#define OFR_SATEN (1u << 25)
#define OFR_POS (1u << 24)
#define CFGR_JQDIS (1u << 31)
#define SQR1(l, a, b, c) ((l) | ((a) << 6) | ((b) << 12) | ((c) << 18))
#define VREG_DELAY 20000u    /* tADCVREG_STUP is a datasheet value (tens of us); this is far longer at 32 MHz */
#define POSTCAL_DELAY 1000u  /* ADEN not before 4 ADC clock cycles after ADCAL clears (§28.4.9 p.1212) */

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
    R32(ADC_CR) = (R32(ADC_CR) & ~CR_RS) | bit;          /* S: ADC_CR command bits (rs); §28.6.3 p.1282-1285 */
}
static void start(void)
{
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear EOSMP/EOC/EOS/OVR by writing 1 (EOC must not be high at ADSTART); §28.6.1 p.1279, §28.4.15 p.1218-1219 */
    cr_cmd(CR_ADSTART);                                  /* S: ADSTART with ADEN = 1, ADDIS = 0; §28.4.15 p.1218-1219, §28.6.3 p.1284 */
}
static void enable(uint32_t code)
{
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 1, clear ADRDY; §28.4.9 p.1212 */
    cr_cmd(CR_ADEN);                                     /* S: enable step 2, ADEN; §28.4.9 p.1212 */
    wait_set(ADC_ISR, ISR_ADRDY, code);                  /* enable step 3: wait ADRDY */
}
/* stop regular conversions if any (ADSTP), then disable (ADDIS) */
static void stop_disable(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: disable step 1, ADSTP; §28.4.9 p.1213, §28.4.17 p.1220 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    cr_cmd(CR_ADDIS);                                    /* S: disable step 2, ADDIS; §28.4.9 p.1213 */
    wait_clr(ADC_CR, CR_ADEN, code + 1);                 /* disable step 3: wait ADEN = 0 */
}

/* empty the three-stage DR FIFO: three reads, because EOC reads 0 after one read even with data left (§28.4.26 p.1240-1241) */
static void drain(void)
{
    for (int i = 0; i < 3; i++) (void)R32(ADC_DR);
}
/* stop regular conversions (ADSTP) if running, then drain and clear the flags */
static void stop(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP; §28.4.17 p.1220, §28.6.3 p.1283 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    drain();
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags by writing 1; §28.6.1 p.1279 */
}
/* one conversion of channel ch; uses codes n (EOC) and n + 1 (ADSTART clear) */
static uint32_t one(uint32_t ch, uint32_t code)
{
    R32(ADC_SQR1) = SQR1(0u, ch, 0u, 0u);                /* S: L = 0, SQ1 = ch; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_EOC, code);
    uint32_t v = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, code + 1);
    return v;
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* clocks: SYSCLK = HSI 32 MHz after reset (§11.4 p.484); ADC clock = HCLK by default (ADCDACSEL = 000), PRESC = /1 */
    R32(RCC_AHB1ENR) |= (1u << 0);                       /* S: GPDMA1EN; §11.8.26 p.550-552 */
    R32(RCC_AHB2ENR) |= (1u << 10);                      /* S: ADCEN; §11.8.27 p.552-554 */
    R32(RCC_CCIPR5) &= ~7u;                              /* S: ADCDACSEL = 000, rcc_hclk (the reset value); §11.8.44 p.589-591 */
    R32(ADC12_CCR) &= ~((3u << 16) | (0xFu << 18));      /* S: CKMODE = 00 (adc_ker_ck), PRESC = 0000, ADC disabled; §28.4.3 p.1203-1204, §28.7.2 p.1310-1311 */

    /* a. power-up: leave Deep-power-down, enable the regulator, wait tADCVREG_STUP */
    OUT[W_A_CR_RESET] = R32(ADC_CR);
    R32(ADC_CR) = 0;                                     /* S: step 1 DEEPPWD = 0; §28.4.6 p.1208 */
    R32(ADC_CR) = CR_ADVREGEN;                           /* S: step 2 ADVREGEN = 1; §28.4.6 p.1208 */
    delay(VREG_DELAY);                                   /* step 3: startup time, datasheet value */
    OUT[W_A_CR_AFTER_REGULATOR] = R32(ADC_CR);

    /* b. calibration, single-ended (ADCALDIF = 0), with ADEN = 0 */
    cr_cmd(CR_ADCAL);                                    /* S: calibration steps 1-4 (ADCALDIF stays 0); §28.4.8 p.1210 */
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
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 4, clear ADRDY (optional); §28.4.9 p.1212 */
    OUT[W_C_ADRDY_AFTER_W1] = R32(ADC_ISR) & ISR_ADRDY;

    /* configuration: regular-conversion bits are written with ADEN = 1 and ADSTART = 0 (§28.4.10 p.1213) */
    R32(ADC_SMPR1) = (7u << 3) | (7u << 9) | (7u << 15); /* S: SMP1, SMP3, SMP5 = 640.5 cycles; §28.6.6 p.1293 */
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: 12-bit, right aligned, single, SW trigger, OVRMOD = 0, no DMA (JQDIS kept at reset 1); §28.6.4 p.1285-1289 */

    /* d. one conversion of channel 5 */
    R32(ADC_SQR1) = SQR1(0u, 5u, 0u, 0u);                /* S: L = 0, SQ1 = 5; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_EOS, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_D_ADSTART_AFTER] = (R32(ADC_CR) >> 2) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS_AFTER_READ] = (R32(ADC_ISR) >> 3) & 1u;
    R32(ADC_ISR) = ISR_EOS;                              /* S: EOS cleared by writing 1; §28.4.24 p.1234 */
    OUT[W_D_EOS_AFTER_W1] = (R32(ADC_ISR) >> 3) & 1u;

    /* e. sequence 5, 1, 3 polled on EOC, which reading DR clears */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §28.6.11 p.1296-1297 */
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
    R32(ADC_SQR1) = SQR1(0u, 1u, 0u, 0u);                /* S: L = 0, SQ1 = 1; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE506);
    R32(ADC_ISR) = ISR_EOC;                              /* S: EOC cleared by writing 1; §28.4.23 p.1234 */
    OUT[W_E_EOC_AFTER_W1] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_E_DATA_AFTER_W1_CH1] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE507);

    /* f. sequence 5, 1, 3 by GPDMA1 channel 0, request 0 = adc1_dma (Table 142 p.680); ADC one-shot DMA */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(C0FCR) = 0x7F00u;                                /* S: clear TCF..TOF; §16.8.7 p.732-733 */
    R32(C0TR1) = (2u << 0) | (2u << 16) | (1u << 19);    /* S: SDW = DDW = word, SINC = 0, DINC = 1, ports 0; §16.8.10 p.736-740 */
    R32(C0TR2) = 0u;                                     /* S: REQSEL = 0 (adc1_dma), SWREQ = 0, DREQ = 0, TCEM = 00 (block); §16.8.11 p.740-744 */
    R32(C0BR1) = 12u;                                    /* S: BNDT = 12 bytes (3 words); §16.8.12 p.744-745 */
    R32(C0SAR) = ADC_DR;                                 /* S: source address; §16.8.14 p.748 */
    R32(C0DAR) = (uint32_t)BUF;                          /* S: destination address; §16.8.15 p.750 */
    R32(C0LLR) = 0u;                                     /* S: no linked list (direct programming); §16.4.2 p.689-690, §16.8.18 p.753 */
    R32(C0CR) = 1u;                                      /* S: EN = 1; §16.4.2 p.689, §16.8.9 p.736 */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_DMAEN;             /* S: DMAEN = 1, DMACFG = 0 (one shot); §28.4.26 p.1242-1243, §28.6.4 p.1289 */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §28.6.11 p.1296-1297 */
    start();
    wait_set(C0SR, 1u << 8, 0xE601);
    OUT[W_F_TCF] = (R32(C0SR) >> 8) & 1u;
    OUT[W_F_BNDT] = R32(C0BR1) & 0xFFFFu;
    OUT[W_F_CH_EN_AFTER] = R32(C0CR) & 1u;
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§28.6.15 p.1300): masked */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    stop(0xE602);
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: DMAEN = 0 (ADSTART = 0); §28.6.4 p.1289 */
    R32(C0FCR) = 0x7F00u;                                /* S: clear channel flags; §16.8.7 p.732-733 */

    /* g. overrun, OVRMOD = 0: 1, 3, 5, 3 converted with DR not read; the DR FIFO keeps the first three, the fourth
          sets OVR and is lost (§28.4.26 p.1240-1241, Fig.272 p.1241) */
    R32(ADC_SQR1) = SQR1(3u, 1u, 3u, 5u) | (3u << 24);   /* S: L = 3, SQ1..4 = 1, 3, 5, 3; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE701);
    OUT[W_G_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_G_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_G_DR_1ST_CH1] = R32(ADC_DR);
    OUT[W_G_DR_2ND_CH3] = R32(ADC_DR);
    OUT[W_G_DR_3RD_CH5] = R32(ADC_DR);
    delay(ABSENT);
    stop(0xE702);

    /* h. stop: continuous conversions stopped with ADSTP, then ADDIS */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_CONT;              /* S: CONT = 1; §28.6.4 p.1288 */
    R32(ADC_SQR1) = SQR1(0u, 3u, 0u, 0u);                /* S: L = 0, SQ1 = 3; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE801);
    cr_cmd(CR_ADSTP);                                    /* S: ADSTP; §28.4.17 p.1220, §28.6.3 p.1283 */
    wait_clr(ADC_CR, CR_ADSTP | CR_ADSTART, 0xE802);
    OUT[W_H_ADSTP_ADSTART_AFTER] = R32(ADC_CR) & (CR_ADSTP | CR_ADSTART);
    OUT[W_H_ADEN_AFTER_ADSTP] = R32(ADC_CR) & CR_ADEN;
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: CONT = 0; §28.6.4 p.1288 */
    stop(0xE804);                                        /* not converting any more: drains DR, clears the flags */
    cr_cmd(CR_ADDIS);                                    /* S: ADDIS; §28.4.9 p.1213 */
    wait_clr(ADC_CR, CR_ADEN, 0xE803);
    OUT[W_H_CR_AFTER_ADDIS] = R32(ADC_CR);
    OUT[W_H_ADRDY_AFTER_ADDIS] = R32(ADC_ISR) & ISR_ADRDY;

    /* i1. DR FIFO: 5, 1, 3 converted with DR not read. Three results fit, so no overrun although EOC stays 1; each read
           clears EOC while the FIFO still holds data (§28.4.26 p.1240-1241, Fig.272 p.1241) */
    enable(0xE901);
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_EOS, 0xE902);
    OUT[W_I_FIFO_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_FIFO0_CH5] = R32(ADC_DR);
    OUT[W_I_FIFO_EOC_AFTER_1ST_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_I_FIFO1_CH1] = R32(ADC_DR);
    OUT[W_I_FIFO2_CH3] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE903);
    stop(0xE904);

    /* i2. overrun with OVRMOD = 1: the FIFO is off, the second unread result sets OVR and DR holds it (§28.4.26 p.1241, Fig.273 p.1242) */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_OVRMOD;            /* S: OVRMOD = 1; §28.6.4 p.1288 */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE905);
    OUT[W_I_OVR_OVRMOD1] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_DR_OVRMOD1] = R32(ADC_DR);
    delay(ABSENT);
    stop(0xE906);

    /* i3. resolution in CFGR bits 4:3 (§28.6.4 p.1289); 6-bit left-aligned data are byte aligned (Fig.270 p.1239) */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_RES_8;             /* S: RES = 10, 8-bit; §28.6.4 p.1289 */
    OUT[W_I_RES8_CH3] = one(3u, 0xE907);
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_RES_6 | CFGR_ALIGN; /* S: RES = 11 (6-bit), ALIGN = 1; §28.6.4 p.1288-1289 */
    OUT[W_I_RES6_LEFT_CH5] = one(5u, 0xE909);
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: back to 12-bit, right aligned; §28.6.4 p.1288-1289 */

    /* i4. calibration factor written while ADEN = 1 and ADSTART = 0 (§28.4.8 p.1210-1211, §28.6.22 p.1307) */
    {
        uint32_t f = calS ^ 1u;
        R32(ADC_CALFACT) = f;                            /* S: CALFACT_S written with ADEN = 1, ADSTART = 0; §28.4.8 p.1210-1211, §28.6.22 p.1307 */
        OUT[W_I_CALFACT_WRITTEN] = f;
        OUT[W_I_CALFACT_READBACK_EQ] = ((R32(ADC_CALFACT) & 0x7Fu) == f) ? 1u : 0u;
        R32(ADC_CALFACT) = calS;                         /* S: restore the calibrated factor; §28.4.8 p.1211 */
    }

    /* i5. auto-delayed mode (AUTDLY = 1, CONT = 1): a new conversion starts only after DR is read or EOC cleared (§28.4.27 p.1243-1244) */
    R32(ADC_CFGR) = CFGR_JQDIS | CFGR_CONT | CFGR_AUTDLY; /* S: CONT = 1, AUTDLY = 1; §28.6.4 p.1288 */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §28.6.11 p.1296-1297 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE90B);
    delay(ABSENT);
    OUT[W_I_AUTDLY_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_AUTDLY_DATA0_CH1] = R32(ADC_DR);
    wait_set(ADC_ISR, ISR_EOC, 0xE90C);
    OUT[W_I_AUTDLY_DATA1_CH3] = R32(ADC_DR);
    stop(0xE90D);
    R32(ADC_CFGR) = CFGR_JQDIS;                          /* S: CONT = 0, AUTDLY = 0; §28.6.4 p.1288 */

    /* i6. offset 1: subtracted (signed result, Fig.269 p.1239) or added (OFFSETPOS), with saturation if SATEN (§28.4.26 p.1237-1240) */
    R32(ADC_OFR1) = OFR_EN | OFR_CH(1) | 1000u;          /* S: OFFSET_EN = 1, OFFSET_CH = 1, OFFSET = 1000 (ADSTART = 0); §28.6.17 p.1303-1304 */
    OUT[W_I_OFFSET_NEG_CH1] = one(1u, 0xE90E) & 0xFFFFu; /* DR bits 31:16 are reserved: masked */
    R32(ADC_OFR1) = OFR_EN | OFR_CH(1) | OFR_SATEN | 1000u; /* S: SATEN = 1; §28.6.17 p.1303 */
    OUT[W_I_OFFSET_SAT0_CH1] = one(1u, 0xE910) & 0xFFFFu;
    R32(ADC_OFR1) = OFR_EN | OFR_CH(1) | OFR_POS | 1000u; /* S: OFFSETPOS = 1; §28.6.17 p.1304 */
    OUT[W_I_OFFSET_POS_CH1] = one(1u, 0xE912) & 0xFFFFu;
    R32(ADC_OFR1) = OFR_EN | OFR_CH(5) | OFR_SATEN | OFR_POS | 2000u; /* S: SATEN = OFFSETPOS = 1 on channel 5; §28.6.17 p.1303-1304 */
    OUT[W_I_OFFSET_SATFFF_CH5] = one(5u, 0xE914) & 0xFFFFu;
    R32(ADC_OFR1) = 0u;                                  /* S: offset 1 off; §28.6.17 p.1303 */

    /* i7. ADEN cannot be set during four ADC clock cycles after ADCAL clears (§28.4.9 p.1212 caution).
           ADC clock made slow (HCLK/256) so that the window is about 1000 CPU cycles. */
    stop_disable(0xE916);
    R32(ADC12_CCR) = (R32(ADC12_CCR) & ~(0xFu << 18)) | (0xBu << 18); /* S: PRESC = 1011, /256, ADC disabled; §28.7.2 p.1310 */
    cr_cmd(CR_ADCAL);                                    /* S: calibration with ADEN = 0; §28.4.8 p.1210 */
    wait_clr(ADC_CR, CR_ADCAL, 0xE918);
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: clear ADRDY; §28.4.9 p.1212 */
    cr_cmd(CR_ADEN);                                     /* S: ADEN at once after ADCAL = 0 (within the 4-cycle window); §28.4.9 p.1212 caution */
    OUT[W_I_ADEN_RIGHT_AFTER_CAL] = R32(ADC_CR) & CR_ADEN;
    OUT[W_I_ADRDY_RIGHT_AFTER_CAL] = appears(ADC_ISR, ISR_ADRDY);
    if (R32(ADC_CR) & CR_ADEN) stop_disable(0xE919);

    /* i8. synchronous clock: CKMODE = 10, adc_hclk/2 (§28.4.3 p.1203); PRESC has no effect then (§28.7.2 p.1310) */
    R32(ADC12_CCR) = (R32(ADC12_CCR) & ~((3u << 16) | (0xFu << 18))) | (2u << 16); /* S: CKMODE = 10, PRESC = 0, ADC disabled; §28.7.2 p.1310-1311 */
    enable(0xE91B);
    OUT[W_I_SYNC_CLOCK_CH5] = one(5u, 0xE91C);
    stop_disable(0xE91E);

    /* i9. writing DEEPPWD = 1 clears ADVREGEN (§28.4.6 p.1208 note) */
    R32(ADC_CR) = CR_DEEPPWD | CR_ADVREGEN;              /* S: DEEPPWD = 1 with ADC disabled; §28.4.6 p.1208, §28.6.3 p.1282 */
    OUT[W_I_CR_AFTER_DEEPPWD] = R32(ADC_CR);

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
