/* ADC expected-behaviour firmware for STM32U575 ADC1 (14-bit ADC12 instance, RM0456 Rev 7), written from the
   reference manual only. ADC4 is not used.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF+ = 3.3 V): ADC1_IN1 0.5, ADC1_IN3 1.5, ADC1_IN5 2.5; results are 14-bit unless named.
   Pins: RM0456 lists ADCx_INy without a pin map (§33.4.2 Table 304 p.1271); the map is in the datasheet. GPIO pins are in
   analog mode after reset (GPIOA_MODER reset 0xABFF FFFF, §13.4.1 p.633), so no GPIO write is needed. */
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
#define W_A_CFGR1_RESET 5
#define W_A_CR_AFTER_DEEPPWD0 6
#define W_A_LDORDY 7
#define W_A_CR_AFTER_REGULATOR 8
#define W_B_CR_AFTER_CAL 9
#define W_B_CALFACT2_IDX0 10
#define W_B_CALFACT2_IDX9 11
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
#define W_E_DATA1_CH1 23
#define W_E_EOC1_AFTER_READ 24
#define W_E_DATA2_CH3 25
#define W_E_EOC2_AFTER_READ 26
#define W_E_EOS 27
#define W_E_OVR 28
#define W_E_EOC_AFTER_W1 29
#define W_E_DATA_AFTER_W1_CH1 30
#define W_F_TCF 31
#define W_F_BNDT 32
#define W_F_CH_EN_AFTER 33
#define W_F_BUF0_CH5 34
#define W_F_BUF1_CH1 35
#define W_F_BUF2_CH3 36
#define W_F_OVR 37
#define W_G_OVR 38
#define W_G_EOC 39
#define W_G_DR_FIRST 40
#define W_H_ADSTP_ADSTART_AFTER 41
#define W_H_ADEN_AFTER_ADSTP 42
#define W_H_CR_AFTER_ADDIS 43
#define W_H_ADRDY_AFTER_ADDIS 44
#define W_I_FIFO_OVR 45
#define W_I_FIFO0_CH5 46
#define W_I_FIFO_EOC_AFTER_FIRST_READ 47
#define W_I_FIFO1_CH1 48
#define W_I_FIFO2_CH3 49
#define W_I_FIFO_EOC_AFTER_3_READS 50
#define W_I_RES12_CH3 51
#define W_I_RES8_CH5 52
#define W_I_LSHIFT2_CH5 53
#define W_I_AUTDLY_OVR 54
#define W_I_AUTDLY_DATA0_CH1 55
#define W_I_AUTDLY_DATA1_CH3 56
#define W_I_CR_AFTER_DEEPPWD 57
#define W_I_LDORDY_AFTER_DEEPPWD 58
#define N_WORDS 59
/* END WORDS */

/* Addresses: RM0456 Table 6 (memory map and peripheral register boundary addresses) p.145-147 (nonsecure
   aliases); offsets from each register's section. */
#define RCC           0x46020C00u
#define RCC_AHB1ENR   (RCC + 0x088u)
#define RCC_AHB2ENR1  (RCC + 0x08Cu)
#define RCC_AHB3ENR   (RCC + 0x094u)
#define RCC_CCIPR3    (RCC + 0x0E8u)
#define PWR           0x46020800u
#define PWR_SVMCR     (PWR + 0x010u)
#define ADC1          0x42028000u
#define ADC_ISR       (ADC1 + 0x00u)
#define ADC_CR        (ADC1 + 0x08u)
#define ADC_CFGR1     (ADC1 + 0x0Cu)
#define ADC_CFGR2     (ADC1 + 0x10u)
#define ADC_SMPR1     (ADC1 + 0x14u)
#define ADC_PCSEL     (ADC1 + 0x1Cu)
#define ADC_SQR1      (ADC1 + 0x30u)
#define ADC_DR        (ADC1 + 0x40u)
#define ADC_CALFACT   (ADC1 + 0xC4u)
#define ADC_CALFACT2  (ADC1 + 0xC8u)
#define ADC12_CCR     (ADC1 + 0x300u + 0x08u)
#define GPDMA1        0x40020000u
#define C0FCR         (GPDMA1 + 0x5Cu)
#define C0SR          (GPDMA1 + 0x60u)
#define C0CR          (GPDMA1 + 0x64u)
#define C0TR1         (GPDMA1 + 0x90u)
#define C0TR2         (GPDMA1 + 0x94u)
#define C0BR1         (GPDMA1 + 0x98u)
#define C0SAR         (GPDMA1 + 0x9Cu)
#define C0DAR         (GPDMA1 + 0xA0u)
#define C0LLR         (GPDMA1 + 0xCCu)

#define ISR_ADRDY (1u << 0)
#define ISR_EOC   (1u << 2)
#define ISR_EOS   (1u << 3)
#define ISR_OVR   (1u << 4)
#define ISR_LDORDY (1u << 12)
#define ISR_CONV  0x1Eu              /* EOSMP, EOC, EOS, OVR */
#define CR_ADEN   (1u << 0)
#define CR_ADDIS  (1u << 1)
#define CR_ADSTART (1u << 2)
#define CR_ADSTP  (1u << 4)
#define CR_ADCALLIN (1u << 16)
#define CR_CALINDEX(i) ((uint32_t)(i) << 24)
#define CR_ADVREGEN (1u << 28)
#define CR_DEEPPWD (1u << 29)
#define CR_ADCAL  (1u << 31)
#define CR_RS     (CR_ADCAL | (1u << 5) | CR_ADSTP | (1u << 3) | CR_ADSTART | CR_ADDIS | CR_ADEN)  /* "rs" bits */
#define CFGR1_RSV31 (1u << 31)       /* reserved, reset value 1, kept (§33.6.4 p.1348) */
#define CFGR1_DMNGT_ONESHOT (1u << 0)
#define CFGR1_RES(r) ((uint32_t)(r) << 2)
#define CFGR1_OVRMOD (1u << 12)
#define CFGR1_CONT (1u << 13)
#define CFGR1_AUTDLY (1u << 14)
#define CALFACT_CAPTURE (1u << 25)
#define SQR1(l, a, b, c) ((l) | ((a) << 6) | ((b) << 12) | ((c) << 18))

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
static void delay(uint32_t n) { for (volatile uint32_t i = 0; i < n; i++) {} }
static void dmb(void) { __asm volatile("dmb" ::: "memory"); }  /* after CALINDEX/CALFACT accesses (§33.4.8 p.1281-1282) */
/* set one ADC_CR command bit without writing 1 to the other "rs" bits (ADVREGEN, ADCALLIN, CALINDEX kept) */
static void cr_cmd(uint32_t bit)
{
    R32(ADC_CR) = (R32(ADC_CR) & ~CR_RS) | bit;          /* S: ADC_CR command bits (rs); §33.6.3 p.1345-1348 */
}
static void start(void)
{
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear EOSMP/EOC/EOS/OVR by writing 1 (EOC must not be high at ADSTART); §33.6.1 p.1341-1342, §33.4.16 p.1288 */
    cr_cmd(CR_ADSTART);                                  /* S: ADSTART with ADEN = 1, ADDIS = 0; §33.4.16 p.1288, §33.6.3 p.1347 */
}
static void enable(uint32_t code)
{
    R32(ADC_ISR) = ISR_ADRDY;                            /* S: enable step 1, clear ADRDY; §33.4.9 p.1282 */
    cr_cmd(CR_ADEN);                                     /* S: enable step 2, ADEN; §33.4.9 p.1282 */
    wait_set(ADC_ISR, ISR_ADRDY, code);                  /* enable step 3: wait ADRDY */
}
/* stop regular conversions (ADSTP) if running; then read DR until EOC = 0 (empties the DR FIFO, §33.4.26 p.1303) */
static void stop(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP; §33.4.18 p.1289-1290, §33.6.3 p.1347 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    for (int i = 0; i < 8; i++) (void)R32(ADC_DR);       /* empty the eight-stage DR FIFO, whatever EOC says */
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags by writing 1; §33.6.1 p.1341-1342 */
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* power and clocks: SYSCLK = MSIS 4 MHz after reset; ADC kernel clock = HCLK (ADCDACSEL = 000), PRESC /1 */
    R32(RCC_AHB3ENR) |= (1u << 2);                       /* S: PWREN; §11.8.32 p.561-562 */
    R32(PWR_SVMCR) |= (1u << 30);                        /* S: ASV = 1, VDDA valid, mandatory for analog peripherals; §10.10.5 p.451, §10.4.4 p.406 */
    R32(RCC_AHB1ENR) |= (1u << 0);                       /* S: GPDMA1EN; §11.8.29 p.553-555 */
    R32(RCC_AHB2ENR1) |= (1u << 10);                     /* S: ADC12EN; §11.8.30 p.558 */
    R32(RCC_CCIPR3) &= ~(7u << 12);                      /* S: ADCDACSEL = 000, HCLK (HPRE /1, §11.4.13 p.499); §11.8.48 p.595-596 */
    R32(ADC12_CCR) &= ~((0xFu << 18) | 0x1Fu);           /* S: PRESC = 0000 (/1), DUAL = 00000, ADC disabled; §33.7.2 p.1372-1373, §33.4.10 p.1283 */

    /* a. power-up: leave Deep-power-down, enable the regulator, wait LDORDY (§33.4.6 p.1277) */
    OUT[W_A_CR_RESET] = R32(ADC_CR);
    OUT[W_A_CFGR1_RESET] = R32(ADC_CFGR1);
    R32(ADC_CR) = 0u;                                    /* S: step 1, DEEPPWD = 0; §33.4.6 p.1277 */
    OUT[W_A_CR_AFTER_DEEPPWD0] = R32(ADC_CR);
    R32(ADC_CR) = CR_ADVREGEN;                           /* S: step 2, ADVREGEN = 1; §33.4.6 p.1277, §33.6.3 p.1346 */
    wait_set(ADC_ISR, ISR_LDORDY, 0xE101);
    OUT[W_A_LDORDY] = (R32(ADC_ISR) >> 12) & 1u;
    OUT[W_A_CR_AFTER_REGULATOR] = R32(ADC_CR);

    /* b. calibration with linearity (ADCALLIN = 1), ADEN = 0, CAPTURE_COEF = LATCH_COEF = 0, DUAL = 0 (§33.4.8 p.1279) */
    R32(ADC_CR) = CR_ADVREGEN | CR_ADCALLIN;             /* S: procedure step 3, ADCALLIN = 1; §33.4.8 p.1279, §33.6.3 p.1346 */
    dmb();
    R32(ADC_CALFACT) = 0u;                               /* S: step 4, CAPTURE_COEF = LATCH_COEF = 0; §33.4.8 p.1279, §33.6.27 p.1368 */
    dmb();
    cr_cmd(CR_ADCAL);                                    /* S: step 5, ADCAL; §33.4.8 p.1279 */
    wait_clr(ADC_CR, CR_ADCAL, 0xE201);
    OUT[W_B_CR_AFTER_CAL] = R32(ADC_CR);

    /* c. enable, ADRDY */
    enable(0xE301);
    OUT[W_C_ADRDY] = R32(ADC_ISR) & ISR_ADRDY;
    OUT[W_C_ADEN] = R32(ADC_CR) & CR_ADEN;
    /* b, continued: read calibration factors (ADEN = 1, ADSTART = 0; procedure §33.4.8 p.1280, Table 309 p.1281) */
    R32(ADC_CALFACT) = CALFACT_CAPTURE;                  /* S: step 3, CAPTURE_COEF = 1, LATCH_COEF = 0; §33.4.8 p.1280, §33.6.27 p.1368 */
    dmb();
    R32(ADC_CR) = (R32(ADC_CR) & ~(CR_RS | CR_CALINDEX(0xFu))) | CR_CALINDEX(0u); /* S: step 4, CALINDEX = 0000; §33.4.8 p.1280, §33.6.3 p.1345-1346 */
    dmb();
    OUT[W_B_CALFACT2_IDX0] = R32(ADC_CALFACT2);          /* step 5 */
    dmb();
    R32(ADC_CR) = (R32(ADC_CR) & ~(CR_RS | CR_CALINDEX(0xFu))) | CR_CALINDEX(9u); /* S: CALINDEX = 1001 (calibration mode); §33.4.8 Table 309 p.1281 */
    dmb();
    OUT[W_B_CALFACT2_IDX9] = R32(ADC_CALFACT2);
    dmb();
    R32(ADC_CR) = (R32(ADC_CR) & ~(CR_RS | CR_CALINDEX(0xFu)));  /* S: CALINDEX back to 0000; §33.6.3 p.1345-1346 */
    dmb();
    R32(ADC_CALFACT) = 0u;                               /* S: step 7, CAPTURE_COEF = 0; §33.4.8 p.1280 */
    dmb();

    /* configuration: regular-conversion bits are written with ADEN = 1 and ADSTART = 0 (§33.4.10 p.1283) */
    R32(ADC_PCSEL) = (1u << 1) | (1u << 3) | (1u << 5);  /* S: preselect channels 1, 3, 5; §33.4.12 p.1284, §33.6.8 p.1355-1356 */
    R32(ADC_SMPR1) = (7u << 3) | (7u << 9) | (7u << 15); /* S: SMP1, SMP3, SMP5 = 111 (814.5 cycles); §33.4.13 p.1285, §33.6.6 p.1354 */
    R32(ADC_CFGR1) = CFGR1_RSV31;                        /* S: RES = 00 (14-bit), single, SW trigger, OVRMOD = 0, DMNGT = 00; §33.6.4 p.1348-1351 */
    R32(ADC_CFGR2) = 0u;                                 /* S: LSHIFT = 0, no oversampling (right aligned); §33.6.5 p.1351-1354 */

    /* d. one conversion of channel 5 */
    R32(ADC_SQR1) = SQR1(0u, 5u, 0u, 0u);                /* S: L = 0, SQ1 = 5; §33.4.11 p.1284, §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_EOS, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_D_ADSTART_AFTER] = (R32(ADC_CR) >> 2) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOS_AFTER_READ] = (R32(ADC_ISR) >> 3) & 1u;
    R32(ADC_ISR) = ISR_EOS;                              /* S: EOS cleared by writing 1; §33.4.24 p.1296 */
    OUT[W_D_EOS_AFTER_W1] = (R32(ADC_ISR) >> 3) & 1u;

    /* e. sequence 5, 1, 3 polled on EOC, which reading DR clears */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §33.6.9 p.1356-1357 */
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
    R32(ADC_SQR1) = SQR1(0u, 1u, 0u, 0u);                /* S: L = 0, SQ1 = 1; §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE506);
    R32(ADC_ISR) = ISR_EOC;                              /* S: EOC cleared by writing 1; §33.4.23 p.1295 */
    OUT[W_E_EOC_AFTER_W1] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_E_DATA_AFTER_W1_CH1] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE507);

    /* f. sequence 5, 1, 3 by GPDMA1 channel 0, request 0 = adc1_dma (Table 137 p.687); one-shot DMA (DMNGT = 01) */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(C0FCR) = 0x7F00u;                                /* S: clear TCF..TOF; §17.8.7 p.738-739 */
    R32(C0TR1) = (2u << 0) | (2u << 16) | (1u << 19);    /* S: SDW = DDW = word, SINC = 0, DINC = 1, ports 0; §17.8.10 p.742-746 */
    R32(C0TR2) = 0u;                                     /* S: REQSEL = 0 (adc1_dma), SWREQ = 0, DREQ = 0, TCEM = 00 (block); §17.8.11 p.746-749 */
    R32(C0BR1) = 12u;                                    /* S: BNDT = 12 bytes (3 words); §17.8.12 p.750-751 */
    R32(C0SAR) = ADC_DR;                                 /* S: source address; §17.8.14 p.754-755 */
    R32(C0DAR) = (uint32_t)BUF;                          /* S: destination address; §17.8.15 p.756 */
    R32(C0LLR) = 0u;                                     /* S: no linked list (direct programming); §17.4.2 p.694-695, §17.8.18 p.759 */
    R32(C0CR) = 1u;                                      /* S: EN = 1; §17.4.2 p.694, §17.8.9 p.742 */
    R32(ADC_CFGR1) = CFGR1_RSV31 | CFGR1_DMNGT_ONESHOT;  /* S: DMNGT = 01, DMA one-shot (ADEN = 1, ADSTART = 0); §33.4.26 p.1305, §33.6.4 p.1351 */
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §33.6.9 p.1356-1357 */
    start();
    wait_set(C0SR, 1u << 8, 0xE601);
    OUT[W_F_TCF] = (R32(C0SR) >> 8) & 1u;
    OUT[W_F_BNDT] = R32(C0BR1) & 0xFFFFu;
    OUT[W_F_CH_EN_AFTER] = R32(C0CR) & 1u;
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* 14-bit right-aligned data: bits 31:16 are 0 (Fig.237 p.1299), masked as on the other chips */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    stop(0xE602);
    R32(ADC_CFGR1) = CFGR1_RSV31;                        /* S: DMNGT = 00 (ADSTART = 0); §33.6.4 p.1351 */
    R32(C0FCR) = 0x7F00u;                                /* S: clear channel flags; §17.8.7 p.738-739 */

    /* g. overrun, OVRMOD = 0, continuous 1, 3 with DR not read: OVR once the DR FIFO is full (§33.4.26 p.1303) */
    R32(ADC_CFGR1) = CFGR1_RSV31 | CFGR1_CONT;           /* S: CONT = 1; §33.6.4 p.1350 */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE701);
    OUT[W_G_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_G_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_G_DR_FIRST] = R32(ADC_DR);
    stop(0xE702);

    /* h. stop: continuous conversions stopped with ADSTP, then ADDIS */
    R32(ADC_SQR1) = SQR1(0u, 3u, 0u, 0u);                /* S: L = 0, SQ1 = 3 (CONT = 1 kept); §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE801);
    cr_cmd(CR_ADSTP);                                    /* S: ADSTP; §33.4.18 p.1289-1290, §33.6.3 p.1347 */
    wait_clr(ADC_CR, CR_ADSTP | CR_ADSTART, 0xE802);
    OUT[W_H_ADSTP_ADSTART_AFTER] = R32(ADC_CR) & (CR_ADSTP | CR_ADSTART);
    OUT[W_H_ADEN_AFTER_ADSTP] = R32(ADC_CR) & CR_ADEN;
    stop(0xE803);
    R32(ADC_CFGR1) = CFGR1_RSV31;                        /* S: CONT = 0; §33.6.4 p.1350 */
    cr_cmd(CR_ADDIS);                                    /* S: ADDIS (ADSTART = 0); §33.4.9 p.1282, §33.6.3 p.1348 */
    wait_clr(ADC_CR, CR_ADEN, 0xE804);
    OUT[W_H_CR_AFTER_ADDIS] = R32(ADC_CR);
    OUT[W_H_ADRDY_AFTER_ADDIS] = R32(ADC_ISR) & ISR_ADRDY;

    /* i1. DR FIFO: sequence 5, 1, 3 converted without reading, then three reads (§33.4.26 p.1303) */
    enable(0xE901);
    R32(ADC_SQR1) = SQR1(2u, 5u, 1u, 3u);                /* S: L = 2, SQ1..3 = 5, 1, 3; §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_EOS, 0xE902);
    OUT[W_I_FIFO_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_FIFO0_CH5] = R32(ADC_DR);
    OUT[W_I_FIFO_EOC_AFTER_FIRST_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_I_FIFO1_CH1] = R32(ADC_DR);
    OUT[W_I_FIFO2_CH3] = R32(ADC_DR);
    OUT[W_I_FIFO_EOC_AFTER_3_READS] = (R32(ADC_ISR) >> 2) & 1u;
    wait_clr(ADC_CR, CR_ADSTART, 0xE903);
    stop(0xE904);

    /* i2. resolution in CFGR1 bits 3:2 (00 = 14, 01 = 12, 10 = 10, 11 = 8 bits), right aligned (Fig.237 p.1299) */
    R32(ADC_CFGR1) = CFGR1_RSV31 | CFGR1_RES(1u);        /* S: RES = 01, 12-bit (ADEN = 1, ADSTART = 0); §33.4.22 p.1295, §33.6.4 p.1351 */
    R32(ADC_SQR1) = SQR1(0u, 3u, 0u, 0u);                /* S: L = 0, SQ1 = 3; §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE905);
    OUT[W_I_RES12_CH3] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE906);
    R32(ADC_CFGR1) = CFGR1_RSV31 | CFGR1_RES(3u);        /* S: RES = 11, 8-bit; §33.4.22 p.1295, §33.6.4 p.1351 */
    R32(ADC_SQR1) = SQR1(0u, 5u, 0u, 0u);                /* S: L = 0, SQ1 = 5; §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE907);
    OUT[W_I_RES8_CH5] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE908);
    R32(ADC_CFGR1) = CFGR1_RSV31;                        /* S: RES = 00, 14-bit; §33.6.4 p.1351 */

    /* i3. left shift: LSHIFT = 2 puts 14-bit data in bits 15:2 (Fig.239 p.1300) */
    R32(ADC_CFGR2) = 2u << 28;                           /* S: LSHIFT = 0010 (ADSTART = 0); §33.4.26 p.1298-1300, §33.6.5 p.1352 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE909);
    OUT[W_I_LSHIFT2_CH5] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE90A);
    R32(ADC_CFGR2) = 0u;                                 /* S: LSHIFT = 0; §33.6.5 p.1352 */

    /* i4. auto-delayed mode (AUTDLY = 1, CONT = 1): a new conversion starts only after DR is read (§33.4.28 p.1306-1307) */
    R32(ADC_CFGR1) = CFGR1_RSV31 | CFGR1_CONT | CFGR1_AUTDLY; /* S: CONT = 1, AUTDLY = 1; §33.6.4 p.1350 */
    R32(ADC_SQR1) = SQR1(1u, 1u, 3u, 0u);                /* S: L = 1, SQ1 = 1, SQ2 = 3; §33.6.9 p.1356-1357 */
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE90B);
    delay(ABSENT);
    OUT[W_I_AUTDLY_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_AUTDLY_DATA0_CH1] = R32(ADC_DR);
    wait_set(ADC_ISR, ISR_EOC, 0xE90C);
    OUT[W_I_AUTDLY_DATA1_CH3] = R32(ADC_DR);
    stop(0xE90D);
    R32(ADC_CFGR1) = CFGR1_RSV31;                        /* S: CONT = 0, AUTDLY = 0; §33.6.4 p.1350 */

    /* i5. Deep-power-down: setting DEEPPWD clears ADVREGEN; LDORDY then reads 0 (§33.4.6 p.1277 note, §33.6.1 p.1342) */
    cr_cmd(CR_ADDIS);                                    /* S: ADDIS; §33.4.9 p.1282 */
    wait_clr(ADC_CR, CR_ADEN, 0xE90E);
    R32(ADC_CR) = CR_DEEPPWD | CR_ADVREGEN;              /* S: DEEPPWD = 1 (ADC disabled), ADVREGEN written 1; §33.4.6 p.1277, §33.6.3 p.1345 */
    OUT[W_I_CR_AFTER_DEEPPWD] = R32(ADC_CR);
    wait_clr(ADC_ISR, ISR_LDORDY, 0xE90F);
    OUT[W_I_LDORDY_AFTER_DEEPPWD] = (R32(ADC_ISR) >> 12) & 1u;

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
