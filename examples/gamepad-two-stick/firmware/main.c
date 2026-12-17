/* DIY gamepad firmware for STM32F072CBT6 (bare metal).
   - 13 buttons on their schematic pins (internal pull-ups, 5 ms debounce)
   - analog sticks: left on ADC_IN0 (X, PA0) / ADC_IN1 (Y, PA1), right on ADC_IN8 (PB0) / ADC_IN9 (PB1)
   - USB HID gamepad report (buttons, hat = D-pad, X, Y, Rx, Ry); output report = rumble level
   - rumble: TIM3_CH1 PWM on PA6, 20 kHz, duty capped at 60 % (3 V coin motor on 5 V)
   - debug: every report change (and a 500 ms heartbeat) printed on USART1 TX (PA9), 115200 8N1
   - status LED on PB8: on while any button is held, slow blink while USB is not configured */
#include "regs.h"
#include "board.h"
#include "usb.h"

#define SYSCLK_HZ 48000000u
#define RUMBLE_ARR 2399u                 /* 48 MHz / 2400 = 20 kHz */
#define RUMBLE_MAX_PCT 60u

static volatile uint32_t ms_ticks;
void SysTick_Handler(void) { ms_ticks++; }

/* ---------------- clock ---------------- */
static void clock_init(void)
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
static void pin_mode(uint32_t port, int pin, uint32_t mode)   /* 0 in, 1 out, 2 AF, 3 analog */
{
    GPIO_MODER(port) = (GPIO_MODER(port) & ~(3u << (2 * pin))) | (mode << (2 * pin));
}
static void pin_pull(uint32_t port, int pin, uint32_t pull)   /* 0 none, 1 up, 2 down */
{
    GPIO_PUPDR(port) = (GPIO_PUPDR(port) & ~(3u << (2 * pin))) | (pull << (2 * pin));
}
static void pin_af(uint32_t port, int pin, uint32_t af)
{
    if (pin < 8) GPIO_AFRL(port) = (GPIO_AFRL(port) & ~(0xFu << (4 * pin))) | (af << (4 * pin));
    else GPIO_AFRH(port) = (GPIO_AFRH(port) & ~(0xFu << (4 * (pin - 8)))) | (af << (4 * (pin - 8)));
    pin_mode(port, pin, 2);
}

/* button table: order = HID bit order for bits 0..9, D-pad separately */
enum { B_A, B_B, B_X, B_Y, B_L, B_R, B_SELECT, B_START, B_STICK, B_STICK2, B_UP, B_DOWN, B_LEFT, B_RIGHT, NBTN };
static const btn_t buttons[NBTN] = {
    { BTN_A_PORT, BTN_A_PIN, "A" },          { BTN_B_PORT, BTN_B_PIN, "B" },
    { BTN_X_PORT, BTN_X_PIN, "X" },          { BTN_Y_PORT, BTN_Y_PIN, "Y" },
    { BTN_L_PORT, BTN_L_PIN, "L" },          { BTN_R_PORT, BTN_R_PIN, "R" },
    { BTN_SELECT_PORT, BTN_SELECT_PIN, "SELECT" }, { BTN_START_PORT, BTN_START_PIN, "START" },
    { STICK_SW_PORT, STICK_SW_PIN, "STICK" },  { STICK2_SW_PORT, STICK2_SW_PIN, "STICK2" },
    { BTN_UP_PORT, BTN_UP_PIN, "UP" },       { BTN_DOWN_PORT, BTN_DOWN_PIN, "DOWN" },
    { BTN_LEFT_PORT, BTN_LEFT_PIN, "LEFT" }, { BTN_RIGHT_PORT, BTN_RIGHT_PIN, "RIGHT" },
};

static void gpio_init(void)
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

static void led(int on) { GPIO_BSRR(GPIOB_BASE) = on ? (1u << LED_PIN) : (1u << (LED_PIN + 16)); }

/* ---------------- UART ---------------- */
static void uart_init(void)
{
    RCC_APB2ENR |= (1u << 14);               /* USART1EN */
    USART1_BRR = (SYSCLK_HZ + 115200 / 2) / 115200;
    USART1_CR1 = (1u << 3) | 1u;             /* TE, UE */
}
static void uart_putc(char c)
{
    for (int t = 0; t < 20000 && !(USART1_ISR & (1u << 7)); t++) { }   /* TXE */
    USART1_TDR = (uint8_t)c;
}
static void uart_puts(const char *s) { while (*s) uart_putc(*s++); }
static void uart_hex(uint32_t v, int digits)
{
    for (int i = digits - 1; i >= 0; i--) uart_putc("0123456789ABCDEF"[(v >> (4 * i)) & 0xF]);
}
static void uart_dec(uint32_t v)
{
    char b[11]; int n = 0;
    do { b[n++] = '0' + v % 10; v /= 10; } while (v);
    while (n) uart_putc(b[--n]);
}

/* ---------------- ADC ---------------- */
static void adc_init(void)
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
static uint16_t adc_read(int ch)
{
    ADC_CHSELR = 1u << ch;
    ADC_ISR = (1u << 2) | (1u << 3);         /* clear EOC, EOSEQ */
    ADC_CR |= (1u << 2);                     /* ADSTART */
    for (int t = 0; t < 100000 && !(ADC_ISR & (1u << 2)); t++) { }
    return (uint16_t)(ADC_DR & 0xFFF);
}

/* ---------------- rumble PWM ---------------- */
static void rumble_init(void)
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
static uint32_t rumble_set(uint8_t level)    /* 0..255 -> duty, returns duty % */
{
    uint32_t pct = (uint32_t)level * RUMBLE_MAX_PCT / 255u;
    TIM3_CCR1 = (RUMBLE_ARR + 1u) * pct / 100u;
    return pct;
}

/* ---------------- report ---------------- */
static uint8_t hat_from_dpad(int up, int down, int left, int right)
{
    if (up && !down) { if (right && !left) return 1; if (left && !right) return 7; return 0; }
    if (down && !up) { if (right && !left) return 3; if (left && !right) return 5; return 4; }
    if (right && !left) return 2;
    if (left && !right) return 6;
    return 8;                                /* null = centred */
}

static uint8_t to8(uint16_t v12) { return (uint8_t)(v12 >> 4); }

int main(void)
{
    clock_init();
    gpio_init();
    uart_init();
    adc_init();
    rumble_init();
    SYST_RVR = SYSCLK_HZ / 1000u - 1u;
    SYST_CVR = 0;
    SYST_CSR = 7u;                           /* processor clock, interrupt, enable */
    usb_init();

    uart_puts("\r\nGAMEPAD fw 0.1 STM32F072 boot\r\n");

    uint16_t stable = 0, last_raw = 0;
    uint8_t cnt[NBTN] = { 0 };
    uint8_t rep[HID_REPORT_LEN], prev[HID_REPORT_LEN];
    for (int i = 0; i < HID_REPORT_LEN; i++) prev[i] = 0xFF;
    uint32_t last_ms = 0, last_print = 0;
    (void)last_raw;

    for (;;) {
        usb_poll();
        if (ms_ticks == last_ms) continue;
        last_ms = ms_ticks;

        /* debounce: a button changes state after 5 equal samples (1 ms apart) */
        for (int i = 0; i < NBTN; i++) {
            int pressed = !(GPIO_IDR(buttons[i].port) & (1u << buttons[i].pin));
            int cur = (stable >> i) & 1;
            if (pressed != cur) { if (++cnt[i] >= 5) { stable ^= (1u << i); cnt[i] = 0; } }
            else cnt[i] = 0;
        }

        uint16_t ax = adc_read(STICK_X_CH);
        uint16_t ay = adc_read(STICK_Y_CH);
        uint16_t bx = adc_read(STICK2_X_CH);
        uint16_t by = adc_read(STICK2_Y_CH);

        uint16_t bits = stable & 0x3FF;                      /* A B X Y L R SELECT START STICK STICK2 */
        rep[0] = bits & 0xFF;
        rep[1] = bits >> 8;
        rep[2] = hat_from_dpad((stable >> B_UP) & 1, (stable >> B_DOWN) & 1,
                               (stable >> B_LEFT) & 1, (stable >> B_RIGHT) & 1);
        rep[3] = to8(ax);
        rep[4] = 255 - to8(ay);                              /* HID Y grows downward */
        rep[5] = to8(bx);                                    /* right stick: Rx, Ry */
        rep[6] = 255 - to8(by);

        int changed = 0;
        for (int i = 0; i < HID_REPORT_LEN; i++) if (rep[i] != prev[i]) changed = 1;
        if (changed || usb_configured()) usb_send_report(rep, HID_REPORT_LEN);

        /* debug test: START+SELECT held = rumble at full allowed level, unless the host set one */
        static uint8_t host_level;
        if (usb_rumble_new) { usb_rumble_new = 0; host_level = usb_rumble_level; }
        uint8_t level = host_level;
        if (((stable >> B_START) & 1) && ((stable >> B_SELECT) & 1)) level = 255;
        uint32_t duty = rumble_set(level);

        led(stable ? 1 : (!usb_configured() && ((ms_ticks / 500) & 1)));

        if (changed || ms_ticks - last_print >= 500) {
            last_print = ms_ticks;
            uart_puts("HID ");
            for (int i = 0; i < HID_REPORT_LEN; i++) { uart_hex(rep[i], 2); uart_putc(' '); }
            uart_puts("x="); uart_dec(ax); uart_puts(" y="); uart_dec(ay);
            uart_puts(" rx="); uart_dec(bx); uart_puts(" ry="); uart_dec(by);
            uart_puts(" hat="); uart_dec(rep[2]);
            uart_puts(" rumble="); uart_dec(duty); uart_puts("% btn=");
            int any = 0;
            for (int i = 0; i < NBTN; i++) if ((stable >> i) & 1) { if (any) uart_putc('+'); uart_puts(buttons[i].name); any = 1; }
            if (!any) uart_puts("-");
            uart_puts("\r\n");
            for (int i = 0; i < HID_REPORT_LEN; i++) prev[i] = rep[i];
        }
    }
}
