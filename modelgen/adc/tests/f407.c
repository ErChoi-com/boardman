/* ADC1 expected-behaviour firmware for STM32F407 (RM0090 Rev 23), written from the reference manual only.
   Results: 32-bit words at RAM_BASE + 0x100 (word layout below, the same as the .expected.json; see README.md).
   Every register write carries its source as  S: <manual section, page>.  No interrupts are used.
   RCC references are to RM0090 §7 (STM32F405xx/07xx and STM32F415xx/17xx).
   Inputs (volts, VREF+ = 3.3 V): ADC123_IN1 0.5, ADC123_IN3 1.5, ADC12_IN5 2.5.
   Pins (device datasheet, not the RM): IN1 = PA1, IN3 = PA3, IN5 = PA5. */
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
#define W_A_CR2_ON 5
#define W_B_NO_CALIBRATION 6
#define W_C_ADON 7
#define W_D_EOC 8
#define W_D_STRT 9
#define W_D_SWSTART_AFTER 10
#define W_D_DATA_CH5 11
#define W_D_EOC_AFTER_READ 12
#define W_E_DATA0_CH5 13
#define W_E_EOC0_AFTER_READ 14
#define W_E_DATA1_CH1 15
#define W_E_EOC1_AFTER_READ 16
#define W_E_DATA2_CH3 17
#define W_E_EOC2_AFTER_READ 18
#define W_E_OVR 19
#define W_E_EOC_AFTER_WRITE0 20
#define W_E_DATA_AFTER_WRITE0_CH1 21
#define W_F_TCIF0 22
#define W_F_NDTR 23
#define W_F_BUF0_CH5 24
#define W_F_BUF1_CH1 25
#define W_F_BUF2_CH3 26
#define W_F_OVR 27
#define W_F_CR2_DMA_AFTER 28
#define W_G_OVR 29
#define W_G_EOC 30
#define W_G_DR 31
#define W_G_EOC_AFTER_READ 32
#define W_G_EOC_SWSTART_WHILE_OVR 33
#define W_G_OVR_AFTER_CLEAR 34
#define W_G_CONVERTED_WITHOUT_NEW_START 35
#define W_G_DATA_AFTER_RECOVERY_CH3 36
#define W_H_ADON_AFTER 37
#define W_H_SWSTART_READBACK 38
#define W_H_EOC_SWSTART_WHILE_OFF 39
#define W_I_RES8_CH3 40
#define W_I_RES6_LEFT_CH5 41
#define N_WORDS 42
/* END WORDS */

/* Addresses: RM0090 Table 1 (register boundary addresses) p.64-66; offsets from each register's section. */
#define RCC         0x40023800u
#define RCC_AHB1ENR (RCC + 0x30u)
#define RCC_APB2ENR (RCC + 0x44u)
#define GPIOA_MODER 0x40020000u
#define ADC1        0x40012000u
#define ADC_SR      (ADC1 + 0x00u)
#define ADC_CR1     (ADC1 + 0x04u)
#define ADC_CR2     (ADC1 + 0x08u)
#define ADC_SMPR2   (ADC1 + 0x10u)
#define ADC_SQR1    (ADC1 + 0x2Cu)
#define ADC_SQR3    (ADC1 + 0x34u)
#define ADC_DR      (ADC1 + 0x4Cu)
#define ADC_CCR     (ADC1 + 0x300u + 0x04u)
#define DMA2        0x40026400u
#define DMA_LISR    (DMA2 + 0x00u)
#define DMA_LIFCR   (DMA2 + 0x08u)
#define DMA_S0CR    (DMA2 + 0x10u)
#define DMA_S0NDTR  (DMA2 + 0x14u)
#define DMA_S0PAR   (DMA2 + 0x18u)
#define DMA_S0M0AR  (DMA2 + 0x1Cu)

#define SR_EOC   (1u << 1)
#define SR_OVR   (1u << 5)
#define CR1_SCAN (1u << 8)
#define CR1_RES_8 (2u << 24)
#define CR1_RES_6 (3u << 24)
#define CR2_ADON (1u << 0)
#define CR2_DMA  (1u << 8)
#define CR2_EOCS (1u << 10)
#define CR2_ALIGN (1u << 11)
#define CR2_SWSTART (1u << 30)
#define TSTAB_DELAY 20000u   /* tSTAB is a datasheet value; this is far longer at 16 MHz */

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
static void swstart(void)
{
    R32(ADC_CR2) |= CR2_SWSTART;                         /* S: SWSTART starts the regular group (EXTEN = 00); §13.3.4 p.393, §13.13.3 p.420 */
}

void reset(void)
{
    for (int i = 0; i < N_WORDS; i++) OUT[i] = 0;

    /* clocks: HSI 16 MHz, APB2 not divided; ADCCLK = PCLK2 / 2 = 8 MHz */
    R32(RCC_AHB1ENR) |= (1u << 0) | (1u << 22);          /* S: GPIOAEN, DMA2EN; §7.3.10 p.243-245 */
    R32(RCC_APB2ENR) |= (1u << 8);                       /* S: ADC1EN; §7.3.14 p.249-250 */
    R32(GPIOA_MODER) |= (3u << 2) | (3u << 6) | (3u << 10); /* S: PA1, PA3, PA5 analog (11); §8.4.1 p.283, §8.3 p.273 */
    R32(ADC_CCR) &= ~(3u << 16);                         /* S: ADCPRE = 00, PCLK2/2; §13.3.2 p.392, §13.13.16 p.430 */

    /* a. power-up: ADON = 1 wakes the ADC; then tSTAB */
    OUT[W_A_CR2_RESET] = R32(ADC_CR2);
    R32(ADC_CR2) = CR2_ADON;                             /* S: ADON; §13.3.1 p.392 */
    delay(TSTAB_DELAY);                                  /* tSTAB: §13.3.6 p.394 */
    OUT[W_A_CR2_ON] = R32(ADC_CR2);

    /* b. calibration: RM0090 §13 describes none; record that CR2 has no CAL bit set (bits 7:2 reserved) */
    OUT[W_B_NO_CALIBRATION] = R32(ADC_CR2) & 0xFCu;

    /* c. ready: no flag; the tSTAB wait above */
    OUT[W_C_ADON] = R32(ADC_CR2) & CR2_ADON;

    /* configuration */
    R32(ADC_SMPR2) = (7u << 3) | (7u << 9) | (7u << 15); /* S: SMP1, SMP3, SMP5 = 480 cycles; §13.13.5 p.422 */
    R32(ADC_CR1) = 0;                                    /* S: RES = 12-bit, no scan; §13.13.2 p.418 */
    R32(ADC_SQR1) = 0;                                   /* S: L = 0, one conversion; §13.13.9 p.424 */
    R32(ADC_SR) = 0;                                     /* S: flags rc_w0; §13.13.1 p.417 */

    /* d. one software-started conversion of channel 5 */
    R32(ADC_SQR3) = 5;                                   /* S: SQ1 = 5; §13.13.11 p.425 */
    swstart();
    wait_set(ADC_SR, SR_EOC, 0xE401);
    OUT[W_D_EOC] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_D_STRT] = (R32(ADC_SR) >> 4) & 1u;
    OUT[W_D_SWSTART_AFTER] = (R32(ADC_CR2) >> 30) & 1u;
    OUT[W_D_DATA_CH5] = R32(ADC_DR);
    OUT[W_D_EOC_AFTER_READ] = (R32(ADC_SR) >> 1) & 1u;

    /* e. sequence 5, 1, 3 polled: scan with EOCS = 1 (EOC after each conversion, §13.8.2 p.402) */
    R32(ADC_CR1) = CR1_SCAN;                             /* S: scan; §13.3.8 p.395, §13.13.2 p.419 */
    R32(ADC_CR2) = CR2_ADON | CR2_EOCS;                  /* S: EOCS = 1; §13.13.3 p.421 */
    R32(ADC_SQR1) = 2u << 20;                            /* S: L = 2; §13.13.9 p.424 */
    R32(ADC_SQR3) = 5u | (1u << 5) | (3u << 10);         /* S: SQ1..3 = 5, 1, 3; §13.13.11 p.425 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §13.13.1 p.417 */
    swstart();
    for (int i = 0; i < 3; i++) {
        wait_set(ADC_SR, SR_EOC, 0xE501 + i);
        OUT[W_E_DATA0_CH5 + 2 * i] = R32(ADC_DR);
        OUT[W_E_EOC0_AFTER_READ + 2 * i] = (R32(ADC_SR) >> 1) & 1u;
    }
    OUT[W_E_OVR] = (R32(ADC_SR) >> 5) & 1u;
    /* EOC cleared by writing 0 (one conversion of channel 1) */
    R32(ADC_CR1) = 0;                                    /* S: scan off; §13.13.2 p.419 */
    R32(ADC_SQR1) = 0;                                   /* S: L = 0; §13.13.9 p.424 */
    R32(ADC_SQR3) = 1;                                   /* S: SQ1 = 1; §13.13.11 p.425 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §13.13.1 p.417 */
    swstart();
    wait_set(ADC_SR, SR_EOC, 0xE504);
    R32(ADC_SR) = ~SR_EOC & 0x3Fu;                       /* S: write 0 to EOC only (rc_w0); §13.13.1 p.417 */
    OUT[W_E_EOC_AFTER_WRITE0] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_E_DATA_AFTER_WRITE0_CH1] = R32(ADC_DR);

    /* f. sequence 5, 1, 3 by DMA2 stream 0 channel 0 (ADC1: Table 44 p.310) */
    for (int i = 0; i < 3; i++) BUF[i] = 0xA5A5A5A5u;
    R32(DMA_S0CR) = 0;                                   /* S: step 1 stream disabled; §10.3.17 p.324 */
    wait_clr(DMA_S0CR, 1u, 0xE601);
    R32(DMA_LIFCR) = 0x3Du;                              /* S: step 1 clear stream 0 flags; §10.5.3 p.329 */
    R32(DMA_S0PAR) = ADC_DR;                             /* S: step 2 peripheral address; §10.3.17 p.324, §10.5.7 p.333 */
    R32(DMA_S0M0AR) = (uint32_t)BUF;                     /* S: step 3 memory address; §10.5.8 p.334 */
    R32(DMA_S0NDTR) = 3;                                 /* S: step 4 number of data; §10.5.6 p.333 */
    R32(DMA_S0CR) = (0u << 25) | (2u << 13) | (2u << 11) | (1u << 10); /* S: steps 5-9: CHSEL 0, PL 0, direct mode (FCR reset), MSIZE 32, PSIZE 32, MINC, P->M; §10.5.5 p.330-332 */
    R32(DMA_S0CR) |= 1u;                                 /* S: step 10 EN; §10.3.17 p.325 */
    R32(ADC_CR1) = CR1_SCAN;                             /* S: scan; §13.13.2 p.419 */
    R32(ADC_CR2) = CR2_ADON | CR2_DMA;                   /* S: DMA = 1, DDS = 0, EOCS = 0; §13.8.1 p.402, §13.13.3 p.421 */
    R32(ADC_SQR1) = 2u << 20;                            /* S: L = 2; §13.13.9 p.424 */
    R32(ADC_SQR3) = 5u | (1u << 5) | (3u << 10);         /* S: SQ1..3 = 5, 1, 3; §13.13.11 p.425 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §13.13.1 p.417 */
    swstart();
    wait_set(DMA_LISR, 1u << 5, 0xE602);
    OUT[W_F_TCIF0] = (R32(DMA_LISR) >> 5) & 1u;
    OUT[W_F_NDTR] = R32(DMA_S0NDTR);
    OUT[W_F_BUF0_CH5] = BUF[0] & 0xFFFFu;                /* DR bits 31:16 reserved (§13.13.14 p.427): masked */
    OUT[W_F_BUF1_CH1] = BUF[1] & 0xFFFFu;
    OUT[W_F_BUF2_CH3] = BUF[2] & 0xFFFFu;
    OUT[W_F_OVR] = (R32(ADC_SR) >> 5) & 1u;
    OUT[W_F_CR2_DMA_AFTER] = (R32(ADC_CR2) >> 8) & 1u;
    R32(DMA_S0CR) = 0;                                   /* S: stream off before the peripheral; §10.3.17 p.325 warning */
    wait_clr(DMA_S0CR, 1u, 0xE603);
    R32(DMA_LIFCR) = 0x3Du;                              /* S: clear flags; §10.5.3 p.329 */
    R32(ADC_CR2) = CR2_ADON;                             /* S: DMA = 0; §13.13.3 p.421 */
    (void)R32(ADC_DR);

    /* g. overrun: EOCS = 1 enables overrun detection (§13.13.1 p.417); channels 1 then 3, DR left unread */
    R32(ADC_CR1) = CR1_SCAN;                             /* S: scan; §13.13.2 p.419 */
    R32(ADC_CR2) = CR2_ADON | CR2_EOCS;                  /* S: EOCS = 1, DMA = 0; §13.8.2 p.402 */
    R32(ADC_SQR1) = 1u << 20;                            /* S: L = 1, two conversions; §13.13.9 p.424 */
    R32(ADC_SQR3) = 1u | (3u << 5);                      /* S: SQ1 = 1, SQ2 = 3; §13.13.11 p.425 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §13.13.1 p.417 */
    swstart();
    wait_set(ADC_SR, SR_OVR, 0xE701);
    OUT[W_G_OVR] = (R32(ADC_SR) >> 5) & 1u;
    OUT[W_G_EOC] = (R32(ADC_SR) >> 1) & 1u;
    OUT[W_G_DR] = R32(ADC_DR);
    OUT[W_G_EOC_AFTER_READ] = (R32(ADC_SR) >> 1) & 1u;
    /* with OVR still set, a new trigger is expected to be ignored (§13.8.1 p.402, "same as DMA" §13.8.2 p.402) */
    R32(ADC_CR1) = 0;                                    /* S: scan off; §13.13.2 p.419 */
    R32(ADC_SQR1) = 0;                                   /* S: L = 0; §13.13.9 p.424 */
    R32(ADC_SQR3) = 3;                                   /* S: SQ1 = 3; §13.13.11 p.425 */
    swstart();
    OUT[W_G_EOC_SWSTART_WHILE_OVR] = appears(ADC_SR, SR_EOC);
    (void)R32(ADC_DR);
    /* recovery: clear OVR, trigger again (§13.8.2 p.402) */
    R32(ADC_SR) = 0;                                     /* S: clear OVR (and the other flags); §13.8.2 p.402, §13.13.1 p.417 */
    OUT[W_G_OVR_AFTER_CLEAR] = (R32(ADC_SR) >> 5) & 1u;
    OUT[W_G_CONVERTED_WITHOUT_NEW_START] = appears(ADC_SR, SR_EOC);
    if (!OUT[W_G_CONVERTED_WITHOUT_NEW_START]) {
        R32(ADC_CR2) &= ~CR2_SWSTART;                    /* S: SWSTART back to 0 if still set (written 0 only); §13.13.3 p.420 */
        swstart();
    }
    wait_set(ADC_SR, SR_EOC, 0xE702);
    OUT[W_G_DATA_AFTER_RECOVERY_CH3] = R32(ADC_DR);

    /* h. stop: ADON = 0; SWSTART can then not be set and no conversion is launched (§13.13.3 p.420) */
    R32(ADC_CR2) = 0;                                    /* S: ADON = 0, power down; §13.3.1 p.392 */
    OUT[W_H_ADON_AFTER] = R32(ADC_CR2) & CR2_ADON;
    R32(ADC_SR) = 0;                                     /* S: clear flags; §13.13.1 p.417 */
    R32(ADC_CR2) = CR2_SWSTART;                          /* S: SWSTART with ADON = 0; §13.13.3 p.420 note */
    OUT[W_H_SWSTART_READBACK] = (R32(ADC_CR2) >> 30) & 1u;
    OUT[W_H_EOC_SWSTART_WHILE_OFF] = appears(ADC_SR, SR_EOC);

    /* i. resolution in CR1 (RES, §13.13.2 p.418); 6-bit left-aligned data are byte aligned (§13.4 Fig.50 p.398) */
    R32(ADC_CR2) = 0;                                    /* S: SWSTART back to 0; §13.13.3 p.420 */
    R32(ADC_CR2) = CR2_ADON;                             /* S: power up again; §13.3.1 p.392 */
    delay(TSTAB_DELAY);                                  /* tSTAB: §13.3.6 p.394 */
    R32(ADC_CR1) = CR1_RES_8;                            /* S: RES = 10, 8-bit; §13.13.2 p.418 */
    R32(ADC_SQR3) = 3;                                   /* S: SQ1 = 3; §13.13.11 p.425 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §13.13.1 p.417 */
    swstart();
    wait_set(ADC_SR, SR_EOC, 0xE901);
    OUT[W_I_RES8_CH3] = R32(ADC_DR);
    R32(ADC_CR1) = CR1_RES_6;                            /* S: RES = 11, 6-bit; §13.13.2 p.418 */
    R32(ADC_CR2) = CR2_ADON | CR2_ALIGN;                 /* S: ALIGN = 1; §13.13.3 p.421 */
    R32(ADC_SQR3) = 5;                                   /* S: SQ1 = 5; §13.13.11 p.425 */
    R32(ADC_SR) = 0;                                     /* S: clear flags; §13.13.1 p.417 */
    swstart();
    wait_set(ADC_SR, SR_EOC, 0xE902);
    OUT[W_I_RES6_LEFT_CH5] = R32(ADC_DR);
    R32(ADC_CR2) = 0;                                    /* S: ADON = 0; §13.3.1 p.392 */

    OUT[W_DONE] = DONE_MAGIC;
    for (;;) {}
}
