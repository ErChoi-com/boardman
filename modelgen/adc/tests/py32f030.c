/* ADC expected-behaviour firmware for PY32F030 (Puya, Chinese reference manual V1.2, cited as PY32F030_RM with
   its own section numbers and "NNN/412" page numbers), written from the reference manual only. The English
   PY32F003 manual was used as a reading aid; the SVD only to cross-check base addresses.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs (volts, VREF = VCC = 3.3 V): ADC_IN1 0.5, ADC_IN3 1.5, ADC_IN5 2.5.
   Pins: the manual says only that ADC_IN[9:0] are on PA[7:0] and PB[1:0] (§14.2 p.133); ADC_IN1 = PA1,
   ADC_IN3 = PA3, ADC_IN5 = PA5 is the device datasheet's map.
   This ADC has no ADRDY flag, no ADDIS bit and no voltage regulator bit; ADEN is "rs" (writing 0 has no effect,
   §1 p.18, §14.10.3 p.151), so the ADC is never disabled once enabled. Configuration registers are written with
   ADEN = 1 and ADSTART = 0 (§14.3.5 p.136). */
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
#define W_A_ISR_RESET 6
#define W_B_CR_AFTER_CAL 7
#define W_B_CALON 8
#define W_B_CALFAIL 9
#define W_C_ADEN 10
#define W_C_ISR_AFTER_ADEN 11
#define W_D_EOC 12
#define W_D_EOSEQ 13
#define W_D_ADSTART_AFTER 14
#define W_D_DATA_CH5 15
#define W_D_EOC_AFTER_READ 16
#define W_D_EOSEQ_AFTER_READ 17
#define W_D_EOSEQ_AFTER_W1 18
#define W_E_DATA0_CH5 19
#define W_E_EOC0_AFTER_READ 20
#define W_E_DATA1_CH3 21
#define W_E_EOC1_AFTER_READ 22
#define W_E_DATA2_CH1 23
#define W_E_EOC2_AFTER_READ 24
#define W_E_EOSEQ 25
#define W_E_OVR 26
#define W_E_EOC_AFTER_W1 27
#define W_E_DATA_AFTER_W1_CH1 28
#define W_F_TCIF1 29
#define W_F_CNDTR 30
#define W_F_BUF0_CH5 31
#define W_F_BUF1_CH3 32
#define W_F_BUF2_CH1 33
#define W_F_OVR 34
#define W_G_OVR 35
#define W_G_EOC 36
#define W_G_DR_OVRMOD0 37
#define W_H_ADSTP_ADSTART_AFTER 38
#define W_H_ADEN_AFTER_ADSTP 39
#define W_H_EOC_AFTER_ADSTP 40
#define W_I_FORWARD0_CH1 41
#define W_I_FORWARD1_CH3 42
#define W_I_FORWARD2_CH5 43
#define W_I_OVR_OVRMOD1 44
#define W_I_DR_OVRMOD1 45
#define W_I_WAIT_OVR 46
#define W_I_WAIT_DATA0_CH1 47
#define W_I_WAIT_DATA1_CH3 48
#define W_I_LEFT12_CH3 49
#define W_I_ADEN_AFTER_W0 50
#define W_I_DATA_AFTER_W0_CH3 51
#define N_WORDS 52
/* END WORDS */

/* Addresses: PY32F030_RM §3.3 表 3-2 p.22-23; offsets from each register's section. */
#define RCC          0x40021000u
#define RCC_IOPENR   (RCC + 0x34u)
#define RCC_AHBENR   (RCC + 0x38u)
#define RCC_APBENR2  (RCC + 0x40u)
#define GPIOA_MODER  0x50000000u
#define SYSCFG_CFGR3 (0x40010000u + 0x1Cu)
#define ADC          0x40012400u
#define ADC_ISR      (ADC + 0x00u)
#define ADC_CR       (ADC + 0x08u)
#define ADC_CFGR1    (ADC + 0x0Cu)
#define ADC_CFGR2    (ADC + 0x10u)
#define ADC_SMPR     (ADC + 0x14u)
#define ADC_CHSELR   (ADC + 0x28u)
#define ADC_DR       (ADC + 0x40u)
#define ADC_CCSR     (ADC + 0x44u)
#define DMA1         0x40020000u
#define DMA_ISR      (DMA1 + 0x00u)
#define DMA_IFCR     (DMA1 + 0x04u)
#define DMA_CCR1     (DMA1 + 0x08u)
#define DMA_CNDTR1   (DMA1 + 0x0Cu)
#define DMA_CPAR1    (DMA1 + 0x10u)
#define DMA_CMAR1    (DMA1 + 0x14u)

#define ISR_EOC   (1u << 2)
#define ISR_EOSEQ (1u << 3)
#define ISR_OVR   (1u << 4)
#define ISR_CONV  0x1Eu              /* EOSMP, EOC, EOSEQ, OVR */
#define CR_ADEN   (1u << 0)
#define CR_ADSTART (1u << 2)
#define CR_ADSTP  (1u << 4)
#define CR_ADCAL  (1u << 31)
#define CFGR1_DMAEN (1u << 0)
#define CFGR1_SCANDIR (1u << 2)
#define CFGR1_ALIGN (1u << 5)
#define CFGR1_OVRMOD (1u << 12)
#define CFGR1_CONT (1u << 13)
#define CFGR1_WAIT (1u << 14)
#define CH(n) (1u << (n))
#define SETUP_DELAY 2000u    /* after ADEN: "8T" setup (Fig.14-2 p.135), no ready flag; far longer here */
#define POSTCAL_DELAY 1000u  /* ADEN not within 4 ADC clocks after ADCAL clears (§14.3.3 p.135 warning) */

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
/* ADC_CR bits are all "rs": write the one command bit, 0 elsewhere (0 has no effect, §1 p.18) */
static void cr_cmd(uint32_t bit)
{
    R32(ADC_CR) = bit;                                   /* S: ADC_CR command bit (rs); §14.10.3 p.150-151, §1 p.18 */
}
/* configuration registers: ADEN = 1 and ADSTART = 0 (§14.3.5 p.136) */
static void cfgr1(uint32_t v)
{
    R32(ADC_CFGR1) = v;                                  /* S: ADC_CFGR1 (ADEN = 1, ADSTART = 0; RESSEL kept 00); §14.3.5 p.136, §14.10.4 p.151-153 */
}
static void chselr(uint32_t v)
{
    R32(ADC_CHSELR) = v;                                 /* S: ADC_CHSELR (ADSTART = 0); §14.3.6 p.136-137, §14.10.8 p.155 */
}
static void start(void)
{
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear EOSMP/EOC/EOSEQ/OVR by writing 1; §14.10.1 p.149 */
    cr_cmd(CR_ADSTART);                                  /* S: ADSTART (ADEN = 1); §14.3.11 p.138, §14.10.3 p.151 */
}
/* stop with ADSTP if running (§14.3.13 p.139), read DR, clear flags */
static void stop(uint32_t code)
{
    if (R32(ADC_CR) & CR_ADSTART) {
        cr_cmd(CR_ADSTP);                                /* S: ADSTP (ADSTART = 1); §14.3.13 p.139, §14.10.3 p.151 */
        wait_clr(ADC_CR, CR_ADSTART | CR_ADSTP, code);
    }
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags by writing 1; §14.10.1 p.149 */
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

    /* clocks: SYSCLK = HSISYS after reset (RCC_CFGR SW = 000), PCLK = HCLK (PPRE = 000) (§8.6.3 p.66-67);
       ADC clock = PCLK (CKMODE = 0000, reset value), which the calibration needs (system clock, §14.3.2 p.135) */
    R32(RCC_IOPENR) |= (1u << 0);                        /* S: GPIOAEN; §8.6.13 p.73 */
    R32(RCC_AHBENR) |= (1u << 0);                        /* S: DMAEN; §8.6.14 p.73-74 */
    R32(RCC_APBENR2) |= (1u << 20) | (1u << 0);          /* S: ADCEN, SYSCFGEN; §8.6.16 p.75-76 */
    R32(GPIOA_MODER) |= (3u << 2) | (3u << 6) | (3u << 10); /* S: PA1, PA3, PA5 analog (11, also the reset state); §9.4.1 p.88 */
    R32(ADC_CFGR2) = 0u;                                 /* S: CKMODE = 0000, PCLK (ADEN = 0, ADCAL = 0); §14.3.4 p.136, §14.10.5 p.153-154 */

    /* a. power-up: reset values; there is no regulator or ready flag */
    OUT[W_A_CR_RESET] = R32(ADC_CR);
    OUT[W_A_CFGR1_RESET] = R32(ADC_CFGR1);
    OUT[W_A_ISR_RESET] = R32(ADC_ISR);

    /* b. software calibration: ADEN = 0, CKMODE = system clock, ADCAL = 1, wait ADCAL = 0 (§14.3.2 p.135) */
    cr_cmd(CR_ADCAL);                                    /* S: ADCAL = 1 with ADEN = 0; §14.3.2 p.135, §14.10.3 p.151 */
    wait_clr(ADC_CR, CR_ADCAL, 0xE201);
    OUT[W_B_CR_AFTER_CAL] = R32(ADC_CR);
    OUT[W_B_CALON] = (R32(ADC_CCSR) >> 31) & 1u;
    OUT[W_B_CALFAIL] = (R32(ADC_CCSR) >> 30) & 1u;

    /* c. enable: ADEN = 1, then the setup time (no ready flag, Fig.14-2 p.135) */
    delay(POSTCAL_DELAY);
    cr_cmd(CR_ADEN);                                     /* S: enable, ADEN = 1; §14.3.3 p.135, §14.10.3 p.151 */
    delay(SETUP_DELAY);
    OUT[W_C_ADEN] = R32(ADC_CR) & CR_ADEN;
    OUT[W_C_ISR_AFTER_ADEN] = R32(ADC_ISR);

    /* configuration (ADEN = 1, ADSTART = 0) */
    R32(ADC_SMPR) = 7u;                                  /* S: SMP = 111, 239.5 cycles (ADSTART = 0); §14.3.7 p.137, §14.10.6 p.154 */
    cfgr1(0u);                                           /* 12-bit, right aligned, single, SCANDIR = 0, OVRMOD = 0, no DMA */
    chselr(CH(5));

    /* d. one conversion of channel 5 */
    start();
    wait_set(ADC_ISR, ISR_EOSEQ, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOSEQ] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_D_ADSTART_AFTER] = (R32(ADC_CR) >> 2) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_D_EOSEQ_AFTER_READ] = (R32(ADC_ISR) >> 3) & 1u;
    R32(ADC_ISR) = ISR_EOSEQ;                            /* S: EOSEQ cleared by writing 1; §14.4.3 p.141, §14.10.1 p.149 */
    OUT[W_D_EOSEQ_AFTER_W1] = (R32(ADC_ISR) >> 3) & 1u;

    /* e. channels 1, 3, 5 with SCANDIR = 1 (order 5, 3, 1; no arbitrary order exists), polled; reading DR clears EOC */
    cfgr1(CFGR1_SCANDIR);
    chselr(CH(1) | CH(3) | CH(5));
    start();
    for (int i = 0; i < 3; i++) {
        wait_set(ADC_ISR, ISR_EOC, 0xE501 + i);
        OUT[W_E_DATA0_CH5 + 2 * i] = R32(ADC_DR);
        OUT[W_E_EOC0_AFTER_READ + 2 * i] = (R32(ADC_ISR) >> 2) & 1u;
    }
    wait_set(ADC_ISR, ISR_EOSEQ, 0xE504);
    OUT[W_E_EOSEQ] = (R32(ADC_ISR) >> 3) & 1u;
    OUT[W_E_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    wait_clr(ADC_CR, CR_ADSTART, 0xE505);
    chselr(CH(1));
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE506);
    R32(ADC_ISR) = ISR_EOC;                              /* S: EOC cleared by writing 1; §14.4.2 p.141, §14.10.1 p.149 */
    OUT[W_E_EOC_AFTER_W1] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_E_DATA_AFTER_W1_CH1] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE507);

    /* f. the same sequence by DMA channel 1; the request is routed by SYSCFG_CFGR3.DMA1_MAP = 00000 (ADC) */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(SYSCFG_CFGR3) &= ~0x1Fu;                         /* S: DMA1_MAP = 00000, ADC request on channel 1; §10.1.3 p.95-97, §11.3.7 表 11-3 p.103 */
    R32(DMA_CCR1) = 0;                                   /* S: channel off while configured; §11.4.3 p.105-106 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear channel 1 flags; §11.4.2 p.104-105 */
    R32(DMA_CPAR1) = ADC_DR;                             /* S: procedure step 1; §11.3.3 p.101, §11.4.5 p.106-107 */
    R32(DMA_CMAR1) = (uint32_t)BUF;                      /* S: step 2; §11.3.3 p.101, §11.4.6 p.107 */
    R32(DMA_CNDTR1) = 3;                                 /* S: step 3 (written with EN = 0); §11.3.3 p.101, §11.4.4 p.106 */
    R32(DMA_CCR1) = (2u << 10) | (2u << 8) | (1u << 7);  /* S: steps 4-5: PL low, MSIZE 32, PSIZE 32, MINC, read from peripheral, not circular; §11.4.3 p.105-106 */
    R32(DMA_CCR1) |= 1u;                                 /* S: step 6, EN; §11.3.3 p.101, §11.4.3 p.106 */
    cfgr1(CFGR1_SCANDIR | CFGR1_DMAEN);                  /* DMAEN = 1, DMACFG = 0 (one shot, §14.5.5.1 p.145) */
    chselr(CH(1) | CH(3) | CH(5));
    start();
    wait_set(DMA_ISR, 1u << 1, 0xE601);
    OUT[W_F_TCIF1] = (R32(DMA_ISR) >> 1) & 1u;
    OUT[W_F_CNDTR] = R32(DMA_CNDTR1);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§14.10.9 p.155): masked */
    OUT[W_F_BUF1_CH3] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH1] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    stop(0xE602);
    cfgr1(0u);                                           /* DMAEN = 0, SCANDIR = 0 */
    R32(DMA_CCR1) = 0;                                   /* S: channel off; §11.4.3 p.106 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear flags; §11.4.2 p.104-105 */

    /* g. overrun, OVRMOD = 0: channels 1 then 3, DR not read; DR keeps the old data (§14.5.2 p.143-144) */
    chselr(CH(1) | CH(3));
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE701);
    OUT[W_G_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_G_EOC] = (R32(ADC_ISR) >> 2) & 1u;
    OUT[W_G_DR_OVRMOD0] = R32(ADC_DR);
    delay(ABSENT);
    stop(0xE702);

    /* h. stop: continuous conversions stopped with ADSTP; the ADC stays enabled (there is no ADDIS) */
    cfgr1(CFGR1_CONT);                                   /* CONT = 1 */
    chselr(CH(3));
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE801);
    cr_cmd(CR_ADSTP);                                    /* S: ADSTP (ADSTART = 1); §14.3.13 p.139, §14.10.3 p.151 */
    wait_clr(ADC_CR, CR_ADSTP | CR_ADSTART, 0xE802);
    OUT[W_H_ADSTP_ADSTART_AFTER] = R32(ADC_CR) & (CR_ADSTP | CR_ADSTART);
    OUT[W_H_ADEN_AFTER_ADSTP] = R32(ADC_CR) & CR_ADEN;
    (void)R32(ADC_DR);
    R32(ADC_ISR) = ISR_CONV;                             /* S: clear flags; §14.10.1 p.149 */
    OUT[W_H_EOC_AFTER_ADSTP] = appears(ADC_ISR, ISR_EOC);
    cfgr1(0u);                                           /* CONT = 0 */

    /* i1. SCANDIR = 0: lowest channel first (§14.3.6 p.136-137) */
    chselr(CH(1) | CH(3) | CH(5));
    read3(W_I_FORWARD0_CH1, 0xE901);

    /* i2. overrun with OVRMOD = 1: DR holds the newest data (§14.5.2 p.144, §14.10.4 p.152) */
    cfgr1(CFGR1_OVRMOD);
    chselr(CH(1) | CH(3));
    start();
    wait_set(ADC_ISR, ISR_OVR, 0xE905);
    OUT[W_I_OVR_OVRMOD1] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_DR_OVRMOD1] = R32(ADC_DR);
    delay(ABSENT);
    stop(0xE906);

    /* i3. wait mode (WAIT = 1, CONT = 1): a new conversion starts only after DR is read or EOC is cleared (§14.6.1 p.145) */
    cfgr1(CFGR1_WAIT | CFGR1_CONT);
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE907);
    delay(ABSENT);
    OUT[W_I_WAIT_OVR] = (R32(ADC_ISR) >> 4) & 1u;
    OUT[W_I_WAIT_DATA0_CH1] = R32(ADC_DR);
    wait_set(ADC_ISR, ISR_EOC, 0xE908);
    OUT[W_I_WAIT_DATA1_CH3] = R32(ADC_DR);
    stop(0xE909);
    cfgr1(0u);

    /* i4. left alignment, 12-bit: DATA[11:0] in bits 15:4 (§14.5.1 p.143) */
    cfgr1(CFGR1_ALIGN);
    chselr(CH(3));
    start();
    wait_set(ADC_ISR, ISR_EOC, 0xE90A);
    OUT[W_I_LEFT12_CH3] = R32(ADC_DR);
    wait_clr(ADC_CR, CR_ADSTART, 0xE90B);
    cfgr1(0u);

    /* i5. ADEN is "rs": writing 0 leaves the ADC enabled (§1 p.18, §14.10.3 p.151) */
    R32(ADC_CR) = 0u;                                    /* S: write 0 to ADEN (no effect on an rs bit); §1 p.18, §14.10.3 p.151 */
    OUT[W_I_ADEN_AFTER_W0] = R32(ADC_CR) & CR_ADEN;
    if (R32(ADC_CR) & CR_ADEN) {                         /* ADSTART only with ADEN = 1 (§14.10.3 p.151 note) */
        start();
        wait_set(ADC_ISR, ISR_EOC, 0xE90C);
        OUT[W_I_DATA_AFTER_W0_CH3] = R32(ADC_DR);
        wait_clr(ADC_CR, CR_ADSTART, 0xE90D);
    }

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
