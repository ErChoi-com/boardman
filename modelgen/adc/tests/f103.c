/* ADC1 expected-behaviour firmware for STM32F103 (RM0008 Rev 21), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   Inputs the harness applies (volts, VREF+ = 3.3 V): ADC12_IN1 0.5, ADC12_IN3 1.5, ADC12_IN5 2.5.
   Pins (device datasheet, not the RM): ADC12_INx = PAx for x = 0..7. */
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define OUT ((volatile uint32_t *)(RAM_BASE + 0x100u))
#define BUF ((volatile uint32_t *)(RAM_BASE + 0x800u))   /* DMA destination, outside the result words */
#define TIMEOUT 3000000u                                  /* polls before a wait gives up and records its code */
#define ABSENT 300000u                                    /* polls used to show that something does NOT happen */
#define DONE_MAGIC 0xADC0D0D0u

/* BEGIN WORDS (must match <chip>.expected.json: word index = #define) */
#define W_DONE 0
#define W_ERR_FIRST 1
#define W_ERR_COUNT 2
#define W_ERR_LAST 3
#define W_A_CR2_RESET 4
#define W_A_CR2_ON 5
#define W_B_RSTCAL_AFTER 6
#define W_B_CR2_AFTER_CAL 7
#define W_B_DR_AFTER_CAL 8
#define W_B_SR_AFTER_CAL 9
#define W_C_ADON 10
#define W_D_EOC 11
#define W_D_STRT 12
#define W_D_SWSTART_AFTER 13
#define W_D_DATA_CH5 14
#define W_D_EOC_AFTER_READ 15
#define W_E_DATA0_CH5 16
#define W_E_EOC0_AFTER_READ 17
#define W_E_DATA1_CH1 18
#define W_E_EOC1_AFTER_READ 19
#define W_E_DATA2_CH3 20
#define W_E_EOC2_AFTER_READ 21
#define W_E_EOC_AFTER_WRITE0 22
#define W_E_DATA_AFTER_WRITE0_CH3 23
#define W_F_TCIF1 24
#define W_F_CNDTR 25
#define W_F_BUF0_CH5 26
#define W_F_BUF1_CH1 27
#define W_F_BUF2_CH3 28
#define W_F_EOC_AFTER_DMA 29
#define W_G_EOC 30
#define W_G_SR_BIT5 31
#define W_G_DR 32
#define W_H_ADON_AFTER 33
#define W_H_EOC_SWSTART_WHILE_OFF 34
#define W_H_SWSTART_READBACK 35
#define W_I_ADON_REWRITE_EOC 36
#define W_I_ADON_REWRITE_DATA_CH3 37
#define W_I_ADON_PLUS_ALIGN_EOC 38
#define W_I_LEFT_ALIGNED_CH3 39
#define N_WORDS 40
/* END WORDS */

/* Addresses: RM0008 Table 3 (register boundary addresses) p.50-52; register offsets from each register's section. */
#define RCC        0x40021000u
#define RCC_CFGR   (RCC + 0x04u)
#define RCC_AHBENR (RCC + 0x14u)
#define RCC_APB2ENR (RCC + 0x18u)
#define GPIOA_CRL  0x40010800u
#define ADC1       0x40012400u
#define ADC_SR     (ADC1 + 0x00u)
#define ADC_CR1    (ADC1 + 0x04u)
#define ADC_CR2    (ADC1 + 0x08u)
#define ADC_SMPR2  (ADC1 + 0x10u)
#define ADC_SQR1   (ADC1 + 0x2Cu)
#define ADC_SQR3   (ADC1 + 0x34u)
#define ADC_DR     (ADC1 + 0x4Cu)
#define DMA1       0x40020000u
#define DMA_ISR    (DMA1 + 0x00u)
#define DMA_IFCR   (DMA1 + 0x04u)
#define DMA_CCR1   (DMA1 + 0x08u)
#define DMA_CNDTR1 (DMA1 + 0x0Cu)
#define DMA_CPAR1  (DMA1 + 0x10u)
#define DMA_CMAR1  (DMA1 + 0x14u)

#define SR_EOC   (1u << 1)
#define SR_STRT  (1u << 4)
#define CR2_ADON (1u << 0)
#define CR2_CAL  (1u << 2)
#define CR2_RSTCAL (1u << 3)
#define CR2_DMA  (1u << 8)
#define CR2_ALIGN (1u << 11)
#define CR2_EXTSEL_SWSTART (7u << 17)
#define CR2_EXTTRIG (1u << 20)
#define CR2_SWSTART (1u << 22)
#define CR1_SCAN (1u << 8)
#define CR2_RUN (CR2_ADON | CR2_EXTTRIG | CR2_EXTSEL_SWSTART)   /* ADC on, regular group started by SWSTART */
#define TSTAB_DELAY 20000u   /* tSTAB is a datasheet value (about 1 us); this is far longer at 8 MHz */
#define CONV_DELAY 50000u    /* one conversion: 239.5 + 12.5 ADCCLK at 4 MHz = 63 us; this is far longer */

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
/* 1 if the flag appears within ABSENT polls, else 0 (not an error: used where the manual says nothing happens) */
static uint32_t appears(uint32_t a, uint32_t m)
{
    for (uint32_t n = 0; n < ABSENT; n++) if (R32(a) & m) return 1;
    return 0;
}
static void delay(uint32_t n) { for (volatile uint32_t i = 0; i < n; i++) {} }

/* one software-started conversion of channel ch (single mode, L = 0) */
static void start_one(uint32_t ch, uint32_t cr2)
{
    R32(ADC_SQR3) = ch;                                  /* S: SQ1 = channel; §11.12.11 p.249 */
    R32(ADC_CR2) = cr2 | CR2_SWSTART;                    /* S: SWSTART starts the regular group (EXTSEL = 111); §11.12.3 p.241 */
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* clocks: ADCCLK = PCLK2 / 2 = 4 MHz from the 8 MHz HSI (ADCCLK max 14 MHz) */
    R32(RCC_CFGR) &= ~(3u << 14);                        /* S: ADCPRE = 00, PCLK2/2; §7.3.2 p.102, ADCCLK 14 MHz max Fig.8 p.93 */
    R32(RCC_APB2ENR) |= (1u << 2) | (1u << 9);           /* S: IOPAEN, ADC1EN; §7.3.7 p.114 */
    R32(RCC_AHBENR) |= (1u << 0);                        /* S: DMA1EN; §7.3.6 p.112 */
    /* PA1, PA3, PA5 analog: MODE = 00, CNF = 00 */
    R32(GPIOA_CRL) &= ~((0xFu << 4) | (0xFu << 12) | (0xFu << 20)); /* S: analog mode; §9.2.1 p.171, §9.1.11 p.169 */

    /* a. power-up: no regulator; the first ADON = 1 wakes the ADC, then tSTAB */
    OUT[W_A_CR2_RESET] = R32(ADC_CR2);
    R32(ADC_CR2) = CR2_ADON;                             /* S: first ADON = 1 wakes from power down; §11.3.1 p.218 */
    delay(TSTAB_DELAY);                                  /* tSTAB before converting: §11.3.6 p.219 */
    OUT[W_A_CR2_ON] = R32(ADC_CR2);

    /* b. calibration: RSTCAL, then CAL (ADON = 1 for at least two ADCCLK cycles before) */
    R32(ADC_CR2) = CR2_ADON | CR2_RSTCAL;                /* S: RSTCAL = 1 initializes the calibration register; §11.12.3 p.242 */
    wait_clr(ADC_CR2, CR2_RSTCAL, 0xE201);
    OUT[W_B_RSTCAL_AFTER] = (R32(ADC_CR2) >> 3) & 1u;
    R32(ADC_CR2) = CR2_ADON | CR2_CAL;                   /* S: CAL = 1 starts calibration; §11.4 p.223, §11.12.3 p.243 */
    wait_clr(ADC_CR2, CR2_CAL, 0xE202);
    OUT[W_B_CR2_AFTER_CAL] = R32(ADC_CR2);
    OUT[W_B_DR_AFTER_CAL] = R32(ADC_DR);                 /* calibration codes stored in ADC_DR: §11.4 p.223 */
    OUT[W_B_SR_AFTER_CAL] = R32(ADC_SR);

    /* c. ready: the manual gives no flag; only the tSTAB wait above */
    OUT[W_C_ADON] = R32(ADC_CR2) & CR2_ADON;

    /* configuration (no conversion is triggered: other CR2 bits change together with ADON, §11.12.3 p.243) */
    R32(ADC_SMPR2) = (7u << 3) | (7u << 9) | (7u << 15); /* S: SMP1, SMP3, SMP5 = 239.5 cycles; §11.12.5 p.245 */
    R32(ADC_CR1) = 0;                                    /* S: independent mode, no scan; §11.12.2 p.238 */
    R32(ADC_SQR1) = 0;                                   /* S: L = 0, one conversion; §11.12.9 p.247 */
    R32(ADC_CR2) = CR2_RUN;                              /* S: EXTTRIG = 1, EXTSEL = 111 (SWSTART); §11.12.3 p.241, §11.7 Table 67 p.225 */
    R32(ADC_SR) = 0;                                     /* S: flags are rc_w0; §11.12.1 p.237 */

    /* d. one software-started conversion of channel 5 */
    start_one(5, CR2_RUN);
    wait_set(ADC_SR, SR_EOC, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_D_STRT] = (R32(ADC_SR) >> 4) & 1u;
    OUT[W_D_SWSTART_AFTER] = (R32(ADC_CR2) >> 22) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_SR) >> 1) & 1u;

    /* e. channels 5, 1, 3 by polling EOC. Scan mode needs DMA on this chip (§11.3.8 p.221), so the order is
          made of three single conversions; EOC is cleared by reading DR, then once by writing 0. */
    {
        static const uint32_t ch[3] = {5, 1, 3};
        for (int i = 0; i < 3; i++) {
            R32(ADC_SR) = 0;                             /* S: clear flags (rc_w0); §11.12.1 p.237 */
            start_one(ch[i], CR2_RUN);
            wait_set(ADC_SR, SR_EOC, 0xE501 + i);
            OUT[W_E_DATA0_CH5 + 2 * i] = R32(ADC_DR);
            OUT[W_E_EOC0_AFTER_READ + 2 * i] = (R32(ADC_SR) >> 1) & 1u;
        }
        start_one(3, CR2_RUN);
        wait_set(ADC_SR, SR_EOC, 0xE504);
        R32(ADC_SR) = ~SR_EOC & 0x1Fu;                   /* S: write 0 to EOC only (rc_w0); §11.12.1 p.237 */
        OUT[W_E_EOC_AFTER_WRITE0] = (R32(ADC_SR) >> 1) & 1u;
        OUT[W_E_DATA_AFTER_WRITE0_CH3] = R32(ADC_DR);
    }

    /* f. the same order by scan + DMA1 channel 1 (ADC1 request: Table 78 p.282) */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(DMA_CCR1) = 0;                                   /* S: channel disabled while configured; §13.4.3 p.286 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear channel 1 flags; §13.4.2 p.285 */
    R32(DMA_CPAR1) = ADC_DR;                             /* S: step 1 peripheral address; §13.3.3 p.278 */
    R32(DMA_CMAR1) = (uint32_t)BUF;                      /* S: step 2 memory address; §13.3.3 p.278 */
    R32(DMA_CNDTR1) = 3;                                 /* S: step 3 number of data; §13.3.3 p.278 */
    R32(DMA_CCR1) = (2u << 10) | (2u << 8) | (1u << 7);  /* S: steps 4-5: PL 0, MSIZE 32, PSIZE 32, MINC, read from peripheral; §13.4.3 p.286 (word access to ADC: §11.12 p.237) */
    R32(DMA_CCR1) |= 1u;                                 /* S: step 6 EN; §13.3.3 p.278 */
    R32(ADC_SQR1) = 2u << 20;                            /* S: L = 2, three conversions; §11.12.9 p.247 */
    R32(ADC_SQR3) = 5u | (1u << 5) | (3u << 10);         /* S: SQ1 = 5, SQ2 = 1, SQ3 = 3; §11.12.11 p.249 */
    R32(ADC_CR1) = CR1_SCAN;                             /* S: scan mode; §11.3.8 p.221, §11.12.2 p.239 */
    R32(ADC_CR2) = CR2_RUN | CR2_DMA;                    /* S: DMA = 1 (required with scan); §11.3.8 p.221, §11.12.3 p.242 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §11.12.1 p.237 */
    R32(ADC_CR2) = CR2_RUN | CR2_DMA | CR2_SWSTART;      /* S: start the group; §11.12.3 p.241 */
    wait_set(DMA_ISR, 1u << 1, 0xE601);
    OUT[W_F_TCIF1] = (R32(DMA_ISR) >> 1) & 1u;
    OUT[W_F_CNDTR] = R32(DMA_CNDTR1);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 are ADC2DATA (§11.12.14 p.251): masked */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_EOC_AFTER_DMA] = (R32(ADC_SR) >> 1) & 1u;
    R32(DMA_CCR1) = 0;                                   /* S: disable channel; §13.4.3 p.286 */
    R32(DMA_IFCR) = 0xFu;                                /* S: clear flags; §13.4.2 p.285 */
    R32(ADC_CR1) = 0;                                    /* S: scan off; §11.12.2 p.239 */
    R32(ADC_SQR1) = 0;                                   /* S: L = 0; §11.12.9 p.247 */
    R32(ADC_CR2) = CR2_RUN;                              /* S: DMA = 0; §11.12.3 p.242 */
    (void)R32(ADC_DR);

    /* g. overrun: this ADC has no overrun flag (ADC_SR bits 31:5 reserved, §11.12.1 p.237). Convert channel 1,
          leave DR unread, convert channel 3: DR is expected to hold the newer result (§11.3.4 p.219, §11.8 p.227). */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §11.12.1 p.237 */
    start_one(1, CR2_RUN);
    wait_set(ADC_SR, SR_EOC, 0xE701);
    R32(ADC_SR) = ~SR_STRT & 0x1Fu;                      /* S: clear STRT only, EOC stays 1 (rc_w0); §11.12.1 p.237 */
    start_one(3, CR2_RUN);
    wait_set(ADC_SR, SR_STRT, 0xE702);                   /* STRT: set when the regular conversion starts, §11.12.1 p.237 */
    delay(CONV_DELAY);
    OUT[W_G_EOC] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_G_SR_BIT5] = (R32(ADC_SR) >> 5) & 1u;
    OUT[W_G_DR] = R32(ADC_DR);

    /* h. stop: ADON = 0 (power down); then SWSTART while off must not convert */
    R32(ADC_CR2) = CR2_EXTTRIG | CR2_EXTSEL_SWSTART;     /* S: ADON = 0 stops conversion, power down; §11.3.1 p.218, §11.12.3 p.243 */
    OUT[W_H_ADON_AFTER] = R32(ADC_CR2) & CR2_ADON;
    R32(ADC_SR) = 0;                                     /* S: clear flags; §11.12.1 p.237 */
    R32(ADC_CR2) = CR2_EXTTRIG | CR2_EXTSEL_SWSTART | CR2_SWSTART; /* S: SWSTART with ADON = 0; §11.12.3 p.241-243 */
    OUT[W_H_EOC_SWSTART_WHILE_OFF] = appears(ADC_SR, SR_EOC);
    OUT[W_H_SWSTART_READBACK] = (R32(ADC_CR2) >> 22) & 1u;

    /* i. chip-specific: writing ADON = 1 again starts a conversion, but not if another CR2 bit changes in the same
          write (§11.3.1 p.218, §11.12.3 p.243 note); left alignment puts D11..D0 at bits 15:4 (§11.5 Fig.28 p.224). */
    R32(ADC_CR2) = CR2_EXTTRIG | CR2_EXTSEL_SWSTART;     /* S: SWSTART back to 0, ADON still 0; §11.12.3 p.241 */
    R32(ADC_CR2) = CR2_RUN;                              /* S: ADON 0 -> 1 wakes the ADC (no conversion); §11.3.1 p.218 */
    delay(TSTAB_DELAY);                                  /* tSTAB: §11.3.6 p.219 */
    R32(ADC_CR2) = CR2_RUN | CR2_RSTCAL;                 /* S: recalibrate after power-up, as recommended; §11.4 p.223, §11.12.3 p.242 */
    wait_clr(ADC_CR2, CR2_RSTCAL, 0xE901);
    R32(ADC_CR2) = CR2_RUN | CR2_CAL;                    /* S: CAL; §11.12.3 p.243 */
    wait_clr(ADC_CR2, CR2_CAL, 0xE902);
    (void)R32(ADC_DR);
    R32(ADC_SQR3) = 3;                                   /* S: SQ1 = 3; §11.12.11 p.249 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §11.12.1 p.237 */
    R32(ADC_CR2) = CR2_RUN;                              /* S: ADON written 1 while 1, nothing else changed: starts a conversion; §11.12.3 p.243 */
    OUT[W_I_ADON_REWRITE_EOC] = wait_set(ADC_SR, SR_EOC, 0xE903) ? 1u : 0u;
    OUT[W_I_ADON_REWRITE_DATA_CH3] = R32(ADC_DR);
    R32(ADC_SR) = 0;                                     /* S: clear flags; §11.12.1 p.237 */
    R32(ADC_CR2) = CR2_RUN | CR2_ALIGN;                  /* S: ADON = 1 with ALIGN changed in the same write: no conversion; §11.12.3 p.243 note */
    OUT[W_I_ADON_PLUS_ALIGN_EOC] = appears(ADC_SR, SR_EOC);
    (void)R32(ADC_DR);
    R32(ADC_SR) = 0;                                     /* S: clear flags; §11.12.1 p.237 */
    R32(ADC_CR2) = CR2_RUN | CR2_ALIGN | CR2_SWSTART;    /* S: SWSTART, left alignment; §11.12.3 p.241-242 */
    wait_set(ADC_SR, SR_EOC, 0xE904);
    OUT[W_I_LEFT_ALIGNED_CH3] = R32(ADC_DR);
    R32(ADC_CR2) = 0;                                    /* S: ADON = 0, power down; §11.12.3 p.243 */

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
