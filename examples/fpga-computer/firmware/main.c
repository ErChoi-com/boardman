/* FPGA computer: power and start-up controller, STM32F072CBU6 (U5).

   Everything is off at reset: resistors on the board hold each enable low. Then, one step after the other:
     source  the USB-C source's current, from the voltage on CC1 / CC2 (5.1k pull-downs)
     rails   1V2, 3V3A, 3V3: on, and in its limits within RAIL_MS, before the next
     FPGA    CRESET released, the flash's pins left alone; CDONE within CDONE_MS
     rest    HDMI, USB PHY and audio on; 5 V for the USB host while the source gives 1.5 A or more, switched on only from
             a supply of HOST_MIN_MV: the switch, the fuse and the cable cost 0.24 V, and the port owes its device 4.4 V
   3V3A comes before 3V3 so that the audio chip's pins, pulled up to 3V3 by the FPGA, never lead its own supply.
   A rail that leaves its limits switches everything off, in the reverse order.

   LED: steady when all is well, else it blinks the number of the fault: 1 = 1V2, 2 = 3V3A, 3 = 3V3, 4 = no CDONE
   (rails stay on, FPGA in reset), 5 = USB host overload (its 5 V stays off, the rest runs). SW2 (reset) starts again.

   The FPGA's design gets into the flash through this chip: load_flash.py, by a debugger on J2 (see the loader below). A new
   board has an empty flash, so it stops at fault 4 and waits for it.

   UART (115200 8N1) goes to the FPGA, which can listen only once it is configured: any character it sends brings the
   whole log again. A debugger finds the same text in `text`. */
#include <stdbool.h>
#include "stm32f072.h"

enum { RAIL_MS = 20, CDONE_MS = 1000, OFF_MS = 5, BAD_MS = 3, SOURCE_MS = 20, HOST_MA = 1500, HOST_MIN_MV = 4650 };
enum { FAULT_CDONE = 4, FAULT_HOST = 5 };

/* port A */
enum { FLASH_SS = 4, FLASH_SCK = 5, FLASH_MISO = 6, FLASH_MOSI = 7, UART_TX = 9, UART_RX = 10, CRESET = 15 };
/* port B */
enum { EN_3V3 = 2, CDONE = 3, HDMI_EN = 4, LED = 8, DAC_UNMUTE = 9, EN_1V2 = 10, EN_3V3A = 11, HOST_EN = 12, HOST_FAULT = 13,
       PHY_RESET = 14, DVI_PD = 15 };
/* ADC inputs; the ones that see half the voltage are marked in what uses them */
enum { IN_5V = 0, IN_3V3 = 1, IN_1V2 = 2, IN_CC1 = 3, IN_CC2 = 8, IN_3V3A = 9 };

static const struct rail { const char *name; uint8_t in, times, enable; uint16_t min_mv, max_mv; } rails[] = {
    {"1V2", IN_1V2, 1, EN_1V2, 1140, 1260},
    {"3V3A", IN_3V3A, 2, EN_3V3A, 3140, 3470},
    {"3V3", IN_3V3, 2, EN_3V3, 3140, 3470},
};
enum { RAILS = sizeof rails / sizeof *rails };

static volatile uint32_t ms;
static int up;                      /* how many rails are on and watched */
static int fault;                   /* the number the LED blinks, 0 for none */
static char text[512];              /* the log */
static unsigned written, sent;

void SysTick_Handler(void) { ms++; }

static void set(int pin, bool high) { GPIOB->BSRR = 1u << (high ? pin : pin + 16); }
static void hold_fpga(bool hold) { GPIOA->BSRR = 1u << (hold ? CRESET + 16 : CRESET); }     /* open drain, pulled up to 3V3 */

/* ---- log: written here, sent by step() while it waits */
static void put(const char *s) { while (*s) text[written++] = *s++; }

static void say(const char *what, const char *how, unsigned n, const char *unit)
{
    char digits[11], *d = digits + 10;
    if (written + 48 > sizeof text)
        written = sent = 0;
    for (*d = 0; n || !*d; n /= 10)
        *--d = '0' + n % 10;
    put(what); put(how); put(d); put(unit); put("\r\n");
}

/* ---- measuring */
static int millivolts(int input)
{
    ADC->CHSELR = 1u << input;
    ADC->CR |= ADC_CR_ADSTART;
    while (!(ADC->ISR & ADC_ISR_EOC)) {}
    return ADC->DR * 3300 / 4095;                   /* reading DR clears EOC; the reference is the 3.3 V supply */
}

static int rail_mv(const struct rail *r) { return millivolts(r->in) * r->times; }
static bool in_limits(const struct rail *r, int mv) { return mv >= r->min_mv && mv <= r->max_mv; }

/* The current the source offers, in mA, once it has been the same for SOURCE_MS; -1 before that. Call once a step.
   The limits are those of a USB-C sink: 0.2, 0.66 and 1.23 V on the CC pin that is connected. */
static int source_ma(void)
{
    static int now = -1, seen = -1, same;
    int cc1 = millivolts(IN_CC1), cc2 = millivolts(IN_CC2), mv = cc1 > cc2 ? cc1 : cc2;
    int ma = mv > 1230 ? 3000 : mv > 660 ? 1500 : mv > 200 ? 500 : 0;
    same = ma == seen ? same + 1 : 0;
    seen = ma;
    if (same == SOURCE_MS)
        now = ma;
    return now;
}

/* What a debugger asks of the loader: it writes data, n and at, then ask; ask is 0 again once it is done. */
enum { JOB_NONE, JOB_ERASE, JOB_WRITE, JOB_READ, JOB_RUN };         /* 64 kB at `at`; n bytes of one page; n bytes; start again */
volatile struct { uint32_t ask, at, n; uint8_t data[256]; } job;
static bool loading;
static void loader(void);

/* ---- time: every wait is made of these, so the rails, the light, the log and the watchdog go on meanwhile */
static void rail_fault(int i, int mv);

static void step(void)              /* 1 ms */
{
    static uint32_t last;
    static int bad[RAILS];
    while (ms == last)
        if (sent < written && USART1->ISR & USART_ISR_TXE)
            USART1->TDR = text[sent++];
    last = ms;
    IWDG->KR = 0xAAAA;
    if (USART1->ISR & USART_ISR_RXNE) {
        (void)USART1->RDR;
        sent = 0;
    }
    unsigned beat = ms / 200 % (2 * fault + 5);
    set(LED, fault ? beat < 2u * fault && beat % 2 == 0 : up == RAILS);
    for (int i = 0; i < up; i++) {
        int mv = rail_mv(&rails[i]);
        bad[i] = in_limits(&rails[i], mv) ? 0 : bad[i] + 1;
        if (bad[i] == BAD_MS)
            rail_fault(i, mv);
    }
    if (job.ask && up == RAILS && !loading)
        loader();
}

/* ---- what is switched */
static void extras(bool on)
{
    set(DVI_PD, on);                /* low = off for all four */
    set(PHY_RESET, on);
    set(HDMI_EN, on);
    set(DAC_UNMUTE, on);
}

static void rail_fault(int i, int mv)       /* does not return */
{
    up = 0;
    fault = i + 1;
    set(HOST_EN, false);
    extras(false);
    hold_fpga(true);
    GPIOA->MODER |= 0xFF00;         /* the flash loses its supply: its pins driven no more */
    for (int k = RAILS - 1; k >= 0; k--) {
        bool was_on = GPIOB->ODR >> rails[k].enable & 1;
        set(rails[k].enable, false);
        for (int t = 0; was_on && t < OFF_MS && rail_mv(&rails[k]) > 300; t++)      /* down before the next */
            step();
    }
    say(rails[i].name, " fail ", mv, " mV");
    for (;;)
        step();
}

/* ---- the loader: the FPGA's configuration flash (W25Q128) on SPI1, while the FPGA is held in reset and lets go of it */
static uint8_t spi(uint8_t out)
{
    *(volatile uint8_t *)&SPI1->DR = out;
    while (!(SPI1->SR & SPI_SR_RXNE)) {}
    return *(volatile uint8_t *)&SPI1->DR;
}

static void flash(uint8_t command, bool address, volatile uint8_t *data, unsigned n, bool write)
{
    GPIOA->BSRR = 1u << (FLASH_SS + 16);
    spi(command);
    for (int shift = 16; address && shift >= 0; shift -= 8)
        spi(job.at >> shift);
    for (unsigned i = 0; i < n; i++) {
        uint8_t in = spi(write ? data[i] : 0);
        if (!write)
            data[i] = in;
    }
    GPIOA->BSRR = 1u << FLASH_SS;
}

static void flash_change(uint8_t command, unsigned n)       /* erase or program, and wait until it is over */
{
    uint8_t busy = 1;
    flash(0x06, false, 0, 0, true);                         /* write enable */
    flash(command, true, job.data, n, true);
    while (busy & 1) {
        step();
        flash(0x05, false, &busy, 1, false);
    }
}

static void loader(void)            /* does not return: it ends in a reset */
{
    loading = true;
    fault = 0;
    set(HOST_EN, false);
    extras(false);
    hold_fpga(true);
    RCC->APB2ENR |= RCC_APB2ENR_SPI1;
    SPI1->CR2 = SPI_CR2_8BIT | SPI_CR2_FRXTH;
    SPI1->CR1 = SPI_CR1_MSTR | SPI_CR1_SSM | SPI_CR1_SSI | SPI_CR1_SPE;        /* mode 0, 4 MHz */
    GPIOA->BSRR = 1u << FLASH_SS;
    GPIOA->MODER = (GPIOA->MODER & ~0xFF00u) | 1u << 2 * FLASH_SS | 2u << 2 * FLASH_SCK | 2u << 2 * FLASH_MISO | 2u << 2 * FLASH_MOSI;
    flash(0xAB, false, 0, 0, true);                         /* out of power-down, where the FPGA leaves it */
    for (;;) {
        step();
        unsigned n = job.n <= sizeof job.data ? job.n : sizeof job.data;
        if (job.ask == JOB_ERASE)
            flash_change(0xD8, 0);
        else if (job.ask == JOB_WRITE)
            flash_change(0x02, n);
        else if (job.ask == JOB_READ)
            flash(0x03, true, job.data, n, false);
        else if (job.ask == JOB_RUN)
            SCB_AIRCR = 0x05FA0004;                         /* a reset: everything off, then on in order */
        job.ask = JOB_NONE;
    }
}

static void start_rail(int i)
{
    int mv = 0;
    set(rails[i].enable, true);
    for (int t = 0, good = 0; t < RAIL_MS; t++) {
        step();
        mv = rail_mv(&rails[i]);
        good = in_limits(&rails[i], mv) ? good + 1 : 0;
        if (good == BAD_MS) {
            up = i + 1;
            say(rails[i].name, " ok ", mv, " mV");
            return;
        }
    }
    rail_fault(i, mv);
}

static void start_fpga(void)        /* it loads itself from the flash: PA4 to PA7 are analog, driving nothing, but in the loader */
{
    int t = 0;
    hold_fpga(false);
    while (!(GPIOB->IDR >> CDONE & 1) && ++t <= CDONE_MS)
        step();
    if (t <= CDONE_MS) {
        say("FPGA", " ok ", t, " ms");
        return;
    }
    hold_fpga(true);
    fault = FAULT_CDONE;
    say("FPGA", " fail, no CDONE in ", CDONE_MS, " ms");
    for (;;)
        step();
}

/* ---- the chip itself; it stays on its internal 8 MHz clock */
static void setup(void)
{
    RCC->AHBENR |= RCC_AHBENR_GPIOAB;
    RCC->APB2ENR |= RCC_APB2ENR_ADC | RCC_APB2ENR_USART1;
    /* Each output register is 0 now: a pin made an output is low. TX is open drain, as CRESET is, so that it feeds no
       current into the FPGA while that has no supply; the board pulls both up to 3V3. 0 input, 1 output, 2 UART, 3 analog. */
    GPIOA->OTYPER = 1u << CRESET | 1u << UART_TX;
    GPIOA->AFRH = 1u << 4 * (UART_TX - 8) | 1u << 4 * (UART_RX - 8);
    GPIOA->MODER = (GPIOA->MODER & 0xF << 26) | 0xFFFF | 2u << 2 * UART_TX | 2u << 2 * UART_RX | 1u << 2 * CRESET;
    GPIOB->MODER = 0xF | 1u << 2 * EN_3V3 | 1u << 2 * HDMI_EN | 1u << 2 * LED | 1u << 2 * DAC_UNMUTE | 1u << 2 * EN_1V2
                 | 1u << 2 * EN_3V3A | 1u << 2 * HOST_EN | 1u << 2 * PHY_RESET | 1u << 2 * DVI_PD;

    SYSTICK->LOAD = 8000 - 1;
    SYSTICK->VAL = 0;
    SYSTICK->CTRL = 7;

    USART1->BRR = 8000000 / 115200;
    USART1->CR1 = USART_CR1_TE | USART_CR1_UE;

    RCC->CR2 |= RCC_CR2_HSI14ON;                    /* the ADC's own clock: a conversion takes 18 us */
    while (!(RCC->CR2 & RCC_CR2_HSI14RDY)) {}
    ADC->CR = ADC_CR_ADCAL;
    while (ADC->CR & ADC_CR_ADCAL) {}
    ADC->SMPR = 7;                                  /* 239.5 clocks, for the 5k behind the dividers */
    do ADC->CR |= ADC_CR_ADEN; while (!(ADC->ISR & ADC_ISR_ADRDY));     /* again: too soon after ADCAL it is ignored */

    IWDG->KR = 0xCCCC;                              /* watchdog: a reset, so all off, after 1 s without a step() */
    IWDG->KR = 0x5555;
    IWDG->PR = 3;
    IWDG->RLR = 1250;
}

int main(void)
{
    setup();
    int ma, told;
    bool host = false;
    while ((ma = source_ma()) < 0)
        step();
    say("5V", " ", millivolts(IN_5V) * 2, " mV");
    say("source", " ", ma, " mA");
    told = ma;
    for (int i = 0; i < RAILS; i++)
        start_rail(i);
    start_fpga();
    extras(true);
    USART1->CR1 |= USART_CR1_RE;                    /* the FPGA drives it from now on */
    for (;;) {
        step();
        ma = source_ma();
        if (ma != told)
            say("source", " ", ma, " mA");
        told = ma;
        if (host && !(GPIOB->IDR >> HOST_FAULT & 1)) {
            host = false;
            set(HOST_EN, host);
            fault = FAULT_HOST;
            say("host 5V", " off, fault ", FAULT_HOST, "");
        }
        bool want = ma >= HOST_MA && (host || millivolts(IN_5V) * 2 >= HOST_MIN_MV);
        if (fault != FAULT_HOST && host != want) {
            host = !host;
            set(HOST_EN, host);
            say("host 5V", host ? " on, source " : " off, source ", ma, " mA");
        }
    }
}

/* ---- start of the program */
extern uint32_t _stack[], _data[], _edata[], _data_flash[], _bss[], _ebss[];

void Reset_Handler(void)
{
    for (uint32_t *to = _data, *from = _data_flash; to < _edata;)
        *to++ = *from++;
    for (uint32_t *p = _bss; p < _ebss;)
        *p++ = 0;
    main();
}

static void stuck(void) { for (;;) {} }             /* the watchdog ends it */

__attribute__((section(".vectors"), used)) static void *const vectors[16] = {
    [0] = _stack, [1] = Reset_Handler, [2] = stuck, [3] = stuck, [11] = stuck, [14] = stuck, [15] = SysTick_Handler,
};
