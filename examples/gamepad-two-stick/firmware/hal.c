/* Hardware layer: everything that touches a register. main.c runs it on the chip; built with
   -DBM_HOST (regs.h then routes every register through bm_reg) it runs on a PC against mocked
   registers, so the property tests can check setup and pin configuration without a board. */
#include "regs.h"
#include "board.h"
#include "hal.h"

/* ---------------- clock ---------------- */
void clock_init(void)
{
    FLASH_ACR = (1u << 4) | 1u;          /* prefetch, 1 wait state for 48 MHz */
    RCC_CR2 |= (1u << 16);               /* HSI48ON */
    for (int t = 0; t < 100000 && !(RCC_CR2 & (1u << 17)); t++) { }   /* HSI48RDY (bounded wait) */
    RCC_CFGR = (RCC_CFGR & ~3u) | 3u;    /* SYSCLK = HSI48 */
    RCC_CFGR3 &= ~(1u << 7);             /* USBSW = HSI48 */
    RCC_APB1ENR |= (1u << 27);           /* CRS clock */
    CRS_CR |= (1u << 6) | (1u << 5);     /* AUTOTRIMEN, CEN: trim HSI48 to USB SOF (CFGR default SYNCSRC=USB) */
}

/* ---------------- GPIO helpers ---------------- */
void pin_mode(uint32_t port, int pin, uint32_t mode)   /* 0 in, 1 out, 2 AF, 3 analog */
{
    GPIO_MODER(port) = (GPIO_MODER(port) & ~(3u << (2 * pin))) | (mode << (2 * pin));
}
void pin_pull(uint32_t port, int pin, uint32_t pull)   /* 0 none, 1 up, 2 down */
{
    GPIO_PUPDR(port) = (GPIO_PUPDR(port) & ~(3u << (2 * pin))) | (pull << (2 * pin));
}
void pin_af(uint32_t port, int pin, uint32_t af)
{
    if (pin < 8) GPIO_AFRL(port) = (GPIO_AFRL(port) & ~(0xFu << (4 * pin))) | (af << (4 * pin));
    else GPIO_AFRH(port) = (GPIO_AFRH(port) & ~(0xFu << (4 * (pin - 8)))) | (af << (4 * (pin - 8)));
    pin_mode(port, pin, 2);
}


void gpio_init(void)
{
    RCC_AHBENR |= (1u << 17) | (1u << 18);   /* GPIOA, GPIOB */
    for (int i = 0; i < NBTN; i++) {
        pin_mode(buttons[i].port, buttons[i].pin, 0);
        pin_pull(buttons[i].port, buttons[i].pin, 1);
    }
    pin_mode(GPIOA_BASE, 0, 3);              /* PA0 analog: STICK_X */
    pin_mode(GPIOA_BASE, 1, 3);              /* PA1 analog: STICK_Y */
    pin_mode(GPIOB_BASE, 0, 3);              /* PB0 analog: STICK2_X */
    pin_mode(GPIOB_BASE, 1, 3);              /* PB1 analog: STICK2_Y */
    pin_pull(GPIOA_BASE, 0, 0);
    pin_pull(GPIOA_BASE, 1, 0);
    pin_pull(GPIOB_BASE, 0, 0);
    pin_pull(GPIOB_BASE, 1, 0);
    pin_mode(GPIOB_BASE, LED_PIN, 1);        /* status LED */
    pin_af(GPIOA_BASE, UART_TX_PIN, 1);      /* USART1_TX = AF1 */
    pin_af(GPIOA_BASE, RUMBLE_PIN, 1);       /* TIM3_CH1 = AF1 */
}

void led(int on) { GPIO_BSRR(GPIOB_BASE) = on ? (1u << LED_PIN) : (1u << (LED_PIN + 16)); }

/* ---------------- UART ---------------- */
void uart_init(void)
{
    RCC_APB2ENR |= (1u << 14);               /* USART1EN */
    USART1_BRR = (SYSCLK_HZ + 115200 / 2) / 115200;
    USART1_CR1 = (1u << 3) | 1u;             /* TE, UE */
}
void uart_putc(char c)
{
    for (int t = 0; t < 20000 && !(USART1_ISR & (1u << 7)); t++) { }   /* TXE */
    USART1_TDR = (uint8_t)c;
}
void uart_puts(const char *s) { while (*s) uart_putc(*s++); }
void uart_hex(uint32_t v, int digits)
{
    for (int i = digits - 1; i >= 0; i--) uart_putc("0123456789ABCDEF"[(v >> (4 * i)) & 0xF]);
}
void uart_dec(uint32_t v)
{
    char b[11]; int n = 0;
    do { b[n++] = '0' + v % 10; v /= 10; } while (v);
    while (n) uart_putc(b[--n]);
}

/* ---------------- ADC ---------------- */
void adc_init(void)
{
    RCC_APB2ENR |= (1u << 9);                /* ADCEN */
    ADC_CFGR2 = (2u << 30);                  /* PCLK/4 = 12 MHz (max 14 MHz) */
    if (ADC_CR & 1u) { ADC_CR |= (1u << 1); for (int t = 0; t < 100000 && (ADC_CR & 1u); t++) { } }
    ADC_CR |= (1u << 31);                    /* ADCAL */
    for (int t = 0; t < 100000 && (ADC_CR & (1u << 31)); t++) { }
    ADC_ISR = 1u;                            /* clear ADRDY */
    ADC_CR |= 1u;                            /* ADEN */
    for (int t = 0; t < 100000 && !(ADC_ISR & 1u); t++) { }
    ADC_SMPR = 7u;                           /* 239.5 cycles: 10k pot source + 100 nF */
    ADC_CFGR1 = 0;                           /* 12-bit, right aligned, single */
}
uint16_t adc_read(int ch)
{
    ADC_CHSELR = 1u << ch;
    ADC_ISR = (1u << 2) | (1u << 3);         /* clear EOC, EOSEQ */
    ADC_CR |= (1u << 2);                     /* ADSTART */
    for (int t = 0; t < 100000 && !(ADC_ISR & (1u << 2)); t++) { }
    return (uint16_t)(ADC_DR & 0xFFF);
}

/* ---------------- rumble PWM ---------------- */
void rumble_init(void)
{
    RCC_APB1ENR |= (1u << 1);                /* TIM3EN */
    TIM3_PSC = 0;
    TIM3_ARR = RUMBLE_ARR;
    TIM3_CCR1 = 0;
    TIM3_CCMR1 = (6u << 4) | (1u << 3);      /* OC1M = PWM1, OC1PE */
    TIM3_CCER = 1u;                          /* CC1E */
    TIM3_EGR = 1u;
    TIM3_CR1 = (1u << 7) | 1u;               /* ARPE, CEN */
}
uint32_t rumble_set(uint8_t level)    /* 0..255 -> capped duty, returns duty % */
{
    uint32_t pct = rumble_pct(level);
    TIM3_CCR1 = (RUMBLE_ARR + 1u) * pct / 100u;
    return pct;
}

/* pressed buttons as logic.h's bits: pin low = pressed (pull-up, switch to GND) */
uint16_t hal_buttons(void)
{
    uint16_t raw = 0;
    for (int i = 0; i < NBTN; i++)
        if (!(GPIO_IDR(buttons[i].port) & (1u << buttons[i].pin))) raw |= (uint16_t)(1u << i);
    return raw;
}

void hal_setup(void)
{
    clock_init();
    gpio_init();
    uart_init();
    adc_init();
    rumble_init();
}
