/* Flight controller firmware, small enough to read: it looks for every chip on the board, reads the two motion sensors a
 * thousand times a second, takes SBUS from the receiver and drives four ESCs. Status goes out on the video port's serial line
 * (UART5, 115200). It has flown on nothing but a simulator. */
#include "regs.h"
#include "board.h"
#include "logic.h"

static volatile uint32_t ms;
static volatile rc_t rc;
static volatile uint32_t rc_at;
static sbus_t sbus;
static uint32_t byte_at;
static uint8_t line[512];                               /* what is still to be said, sent by interrupt: the loop never waits for it */
static volatile uint32_t line_in, line_out;
#define REST_MS 3u                                      /* bytes of a frame follow each other in 0.12 ms, frames after 4 ms or more */
#define RC_LOST_MS 250u

void SysTick_Handler(void) { ms++; }

void USART1_IRQHandler(void)
{
    rc_t got;
    for (uint32_t sr; (sr = USART1->SR) & (1u << 5 | 1u << 3); byte_at = ms)       /* a byte, or an overrun, which reading the byte clears */
        if (sbus_byte(&sbus, (uint8_t)USART1->DR, ms - byte_at >= REST_MS, sr & 15u, &got) && !got.lost) { rc = got; rc_at = ms; }     /* 15: parity, framing, noise, overrun; a frame the receiver marks lost repeats old sticks */
}

void UART5_IRQHandler(void)
{
    while (UART5->SR & 1u << 7) {
        if (line_out == line_in) { UART5->CR1 &= ~(1u << 7); return; }
        UART5->DR = line[line_out++ % sizeof line];
    }
}

/* ---- pins, clocks ---- */
static void af(gpio_t *g, unsigned pin, unsigned fn, unsigned speed)
{
    g->AFR[pin / 8] = (g->AFR[pin / 8] & ~(15u << 4 * (pin % 8))) | fn << 4 * (pin % 8);
    g->OSPEEDR = (g->OSPEEDR & ~(3u << 2 * pin)) | speed << 2 * pin;
    g->MODER = (g->MODER & ~(3u << 2 * pin)) | 2u << 2 * pin;
}
static void out(gpio_t *g, unsigned pin, int level) { g->BSRR = level ? 1u << pin : 1u << (pin + 16); g->MODER = (g->MODER & ~(3u << 2 * pin)) | 1u << 2 * pin; }
static void set(gpio_t *g, unsigned pin, int level) { g->BSRR = level ? 1u << pin : 1u << (pin + 16); }

static int wait_for(volatile uint32_t *r, uint32_t bits)
{
    for (uint32_t n = 0; n < 200000u; n++) if ((*r & bits) == bits) return 1;
    return 0;
}

static void clocks(void)
{
    RCC->AHB1ENR |= 15u;                                /* ports A..D */
    RCC->APB1ENR |= 1u << 0 | 1u << 1 | 1u << 14 | 1u << 15 | 1u << 20 | 1u << 21 | 1u << 28;       /* TIM2 TIM3 SPI2 SPI3 UART5 I2C1 PWR */
    RCC->APB2ENR |= 1u << 1 | 1u << 4 | 1u << 12;       /* TIM8 USART1 SPI1 */
    PWR_CR |= 1u << 14;                                 /* the core supply for 168 MHz */
    RCC->CR |= 1u << 16;                                /* 16 MHz crystal */
    if (!wait_for(&RCC->CR, 1u << 17)) RCC->CR &= ~(1u << 16);      /* it doesn't start: the inside oscillator is 16 MHz too */
    uint32_t src = RCC->CR >> 17 & 1u;
    RCC->PLLCFGR = 16u | 336u << 6 | 0u << 16 | src << 22 | 7u << 24;       /* 16 / 16 * 336 / 2 = 168 MHz, / 7 = 48 MHz for USB */
    RCC->CR |= 1u << 24;
    wait_for(&RCC->CR, 1u << 25);
    FLASH_ACR = 5u | 7u << 8;                           /* five wait states at 168 MHz, prefetch and caches on */
    RCC->CFGR = 5u << 10 | 4u << 13 | 2u;               /* APB1 42 MHz, APB2 84 MHz, run from the PLL */
    SYST_RVR = 168000u - 1u;
    SYST_CVR = 0;
    SYST_CSR = 7u;
}

/* ---- serial ---- */
static void put(char c)                                 /* no room: left out, rather than waited for */
{
    if (line_in - line_out >= sizeof line) return;
    line[line_in % sizeof line] = (uint8_t)c;
    line_in++;
    __asm__("cpsid i");
    UART5->CR1 |= 1u << 7;
    __asm__("cpsie i");
}
static void say(const char *s) { while (*s) put(*s++); }
static void hex(uint32_t v, int digits) { while (digits--) put("0123456789ABCDEF"[v >> 4 * digits & 15]); }
static void num(int32_t v)
{
    char b[11];
    int n = 0;
    uint32_t u = v < 0 ? 0u - (uint32_t)v : (uint32_t)v;
    if (v < 0) put('-');
    do b[n++] = (char)('0' + u % 10); while (u /= 10);
    while (n) put(b[--n]);
}

/* ---- SPI: both sensors and the flash take mode 3 ---- */
static void spi_on(spi_t *s, unsigned div) { s->CR1 = 3u | 1u << 2 | div << 3 | 3u << 8; s->CR1 |= 1u << 6; }
static uint8_t spi(spi_t *s, uint8_t b)
{
    s->DR = b;
    wait_for(&s->SR, 1u);
    return (uint8_t)s->DR;
}
static uint8_t imu_get(const imu_t *m, uint8_t r)
{
    set(m->cs_port, m->cs, 0);
    spi(m->bus, r | 0x80u);
    uint8_t v = spi(m->bus, 0);
    set(m->cs_port, m->cs, 1);
    return v;
}
static void imu_put(const imu_t *m, uint8_t r, uint8_t v) { set(m->cs_port, m->cs, 0); spi(m->bus, r); spi(m->bus, v); set(m->cs_port, m->cs, 1); }
static void imu_read(const imu_t *m, int16_t gyro[3], int16_t accel[3])
{
    uint8_t b[12];
    set(m->cs_port, m->cs, 0);
    spi(m->bus, 0x22u | 0x80u);                         /* OUTX_L_G and the eleven after it */
    for (int k = 0; k < 12; k++) b[k] = spi(m->bus, 0);
    set(m->cs_port, m->cs, 1);
    for (int k = 0; k < 3; k++) {
        gyro[k] = (int16_t)(b[2 * k] | b[2 * k + 1] << 8);
        accel[k] = (int16_t)(b[6 + 2 * k] | b[7 + 2 * k] << 8);
    }
}
static bool imu_start(const imu_t *m)
{
    if (imu_get(m, 0x0F) != m->id) return false;
    imu_put(m, 0x12, 0x44);                             /* CTRL3_C: a sample's bytes belong together, addresses count up */
    imu_put(m, 0x18, 0xE2);                             /* CTRL9_XL: bit 1, which ST wants set on both (no I3C; DEVICE_CONF) */
    imu_put(m, 0x15, 0x02);                             /* CTRL6_C: the gyro's own filter at 166 Hz, ... */
    imu_put(m, 0x13, 0x06);                             /* CTRL4_C: ... on; no I2C on these pins */
    imu_put(m, 0x10, 0x84);                             /* CTRL1_XL: 1.66 kHz, 16 g */
    imu_put(m, 0x11, 0x8C);                             /* CTRL2_G: 1.66 kHz, 2000 degrees a second */
    return imu_get(m, 0x11) == 0x8C;
}

/* ---- I2C1 at 400 kHz: battery monitor and pressure sensor ---- */
static int i2c_wait(uint32_t bits)                      /* a byte takes 25 us; an address nobody answers to (AF) ends it at once */
{
    for (uint32_t n = 0; n < 5000u; n++) {
        uint32_t s = I2C1->SR1;
        if (s & 1u << 10) return 0;
        if ((s & bits) == bits) return 1;
    }
    return 0;
}
static void i2c_on(void)
{
    GPIOB->OTYPER |= 3u << 6;
    out(GPIOB, 6, 1);                                   /* a chip that was cut off in the middle of a byte lets go of the data line after nine clocks */
    for (int k = 0; k < 18; k++) { set(GPIOB, 6, k & 1); for (volatile int w = 0; w < 200; w++) { } }
    af(GPIOB, 6, 4, 1); af(GPIOB, 7, 4, 1);
    I2C1->CR1 = 1u << 15;
    I2C1->CR1 = 0;
    I2C1->CR2 = 42u;
    I2C1->CCR = 1u << 15 | 35u;                         /* 42 MHz / (3 * 35) = 400 kHz */
    I2C1->TRISE = 13u;
    I2C1->CR1 = 1u;
}
static int i2c_start(uint8_t addr_rw)
{
    for (uint32_t n = 0; n < 5000u && I2C1->CR1 & 1u << 9; n++) { }     /* the last STOP first (RM0090, I2C_CR1) */
    I2C1->SR1 = 0;
    I2C1->CR1 |= 1u << 8;
    if (!i2c_wait(1u)) return 0;
    I2C1->DR = addr_rw;
    return i2c_wait(1u << 1);
}
static bool i2c_get(uint8_t addr, uint8_t reg, uint8_t *b, unsigned n)
{
    bool ok = false;
    if (i2c_start((uint8_t)(addr << 1))) {
        (void)I2C1->SR2;
        I2C1->DR = reg;
        if (i2c_wait(1u << 7) && (I2C1->CR1 |= 1u << 10, i2c_start((uint8_t)(addr << 1 | 1)))) {
            if (n == 1) I2C1->CR1 &= ~(1u << 10);
            (void)I2C1->SR2;
            ok = true;
            for (unsigned k = 0; k < n && ok; k++) {
                if (k == n - 1) I2C1->CR1 = (I2C1->CR1 & ~(1u << 10)) | 1u << 9;       /* no more after this one */
                ok = i2c_wait(1u << 6);
                b[k] = (uint8_t)I2C1->DR;
            }
            return ok;
        }
    }
    I2C1->SR1 = 0;
    I2C1->CR1 |= 1u << 9;
    return false;
}
static bool i2c_put(uint8_t addr, uint8_t reg, uint8_t v)
{
    bool ok = i2c_start((uint8_t)(addr << 1));
    if (ok) {
        (void)I2C1->SR2;
        I2C1->DR = reg;
        ok = i2c_wait(1u << 7);
        I2C1->DR = v;
        ok = i2c_wait(1u << 2) && ok;
    }
    I2C1->SR1 = 0;
    I2C1->CR1 |= 1u << 9;
    return ok;
}
static uint32_t battery_mv(void)
{
    uint8_t b[3];                                       /* VBUS: 20 bits of 195.3125 uV, the low four of 24 unused */
    if (!i2c_get(INA228, 0x05, b, 3)) return 0;
    uint32_t n = ((uint32_t)b[0] << 16 | (uint32_t)b[1] << 8 | b[2]) >> 4;
    return (uint32_t)((uint64_t)n * 1953125u / 10000000u);
}

/* ---- motors: 400 pulses a second, 1000 to 2000 us ---- */
static void pwm_on(tim_t *t, uint32_t mhz)
{
    t->PSC = mhz - 1u;
    t->ARR = 2499u;
    t->CCMR1 = t->CCMR2 = 0x6868u;                      /* PWM mode 1, new widths taken over between pulses */
    for (int k = 0; k < 4; k++) t->CCR[k] = PULSE_OFF;
    t->BDTR = 1u << 15;                                 /* TIM8 only: its outputs on (reserved on the others) */
    t->EGR = 1u;
    t->CR1 = 1u << 7 | 1u;
}

static void pins(void)
{
    static const uint8_t spi1[] = {5, 6, 7}, spi3[] = {3, 4, 5}, spi2[] = {13, 14, 15}, tim8[] = {6, 7, 8, 9};
    out(GPIOA, 4, 1); out(GPIOB, 12, 1); out(GPIOA, 15, 1);     /* the three chip selects, up */
    for (int k = 0; k < 3; k++) { af(GPIOA, spi1[k], 5, 2); af(GPIOB, spi3[k], 6, 2); af(GPIOB, spi2[k], 5, 2); }
    af(GPIOA, 9, 7, 1); af(GPIOA, 10, 7, 1);            /* receiver */
    af(GPIOC, 12, 8, 1);                                /* status line out */
    out(GPIOB, 2, 1);                                   /* RX_INV: SBUS idles low, the gate turns it the right way up */
    out(GPIOC, 5, 0);                                   /* BEC10_EN */
    out(GPIOC, 13, 1); out(GPIOC, 14, 1);               /* lamps, lit by a low level */
    out(GPIOA, 2, 0);                                   /* buzzer */
    for (int k = 0; k < 4; k++) af(GPIOC, tim8[k], 3, 1);                                               /* M1..M4 */
    af(GPIOB, 0, 2, 1); af(GPIOB, 1, 2, 1); af(GPIOA, 0, 1, 1); af(GPIOA, 1, 1, 1);                     /* M5..M8 */
}

int main(void)
{
    static const imu_t IMU[2] = {IMU1, IMU2};
    ctl_t ctl = {0};
    uint16_t pulse[4] = {PULSE_OFF, PULSE_OFF, PULSE_OFF, PULSE_OFF};
    bec_t bec = {0};
    float rest[3] = {0, 0, 0};
    clocks();
    pins();
    pwm_on(TIM8, 168); pwm_on(TIM3, 84); pwm_on(TIM2, 84);      /* a motor-off pulse from the first moment on */
    TIM8->CCER = 0x1111u; TIM3->CCER = 0x1100u; TIM2->CCER = 0x0011u;
    UART5->BRR = 42000000u / 115200u;
    UART5->CR1 = 1u << 13 | 1u << 3;
    NVIC_ISER(UART5_IRQn / 32) = 1u << UART5_IRQn % 32;
    spi_on(SPI1, 3); spi_on(SPI2, 2); spi_on(SPI3, 2);          /* 84/16, 42/8, 42/8 = 5.25 MHz each */
    i2c_on();
    while (ms < 30) { }                                 /* the sensors want 10 ms after power-up (ISM330DHCX: 35 typical) */

    say("\r\nflight controller\r\n");
    uint8_t b[3] = {0};
    bool imu_ok[2];
    for (int k = 0; k < 2; k++) { imu_ok[k] = imu_start(&IMU[k]); say(k ? " imu2=" : "imu1="); hex(imu_get(&IMU[k], 0x0F), 2); }
    bool baro = i2c_get(LPS22DF, 0x0F, b, 1) && b[0] == 0xB4 && i2c_put(LPS22DF, 0x10, 0x28) && i2c_put(LPS22DF, 0x11, 0x08);   /* 50 Hz */
    say(" baro="); hex(b[0], 2);
    b[0] = b[1] = 0;
    i2c_get(INA228, 0x3E, b, 2);
    say(" battery-monitor="); hex((uint32_t)b[0] << 8 | b[1], 4);
    set(GPIOA, 15, 0);
    spi(SPI3, 0x9F);
    for (int k = 0; k < 3; k++) b[k] = spi(SPI3, 0);
    set(GPIOA, 15, 1);
    say(" flash="); hex((uint32_t)b[0] << 16 | (uint32_t)b[1] << 8 | b[2], 6);
    say(imu_ok[0] || imu_ok[1] ? "\r\nready\r\n" : "\r\nNO MOTION SENSOR\r\n");

    USART1->BRR = 84000000u / 100000u;                  /* SBUS: 100000 baud, even parity, two stop bits */
    USART1->CR2 = 2u << 12;
    USART1->CR1 = 1u << 13 | 1u << 12 | 1u << 10 | 1u << 5 | 1u << 3 | 1u << 2;
    NVIC_ISER(USART1_IRQn / 32) = 1u << USART1_IRQn % 32;
    IWDG_KR = 0x5555u; IWDG_PR = 3u; IWDG_RLR = 100u; IWDG_KR = 0xCCCCu;        /* 100 ms with nothing done: start again */

    for (uint32_t last = ms, turn = 1;; turn++) {
        while (ms == last) __asm__("wfi");
        uint32_t at = ms;
        float dt = (float)(at - last) * 0.001f;         /* 1 ms, or what it was when something held the loop up */
        last = at;
        IWDG_KR = 0xAAAAu;
        int16_t g[3], a[3];
        float gyro[3] = {0, 0, 0};
        int use = imu_ok[0] ? 0 : 1;
        if (imu_ok[use]) {
            imu_read(&IMU[use], g, a);
            imu_axes(g, IMU[use].map, 0.070f, gyro);    /* 70 millidegrees a second to the bit */
            for (int k = 0; k < 3; k++) {               /* what it reads lying still, learned until the motors may turn */
                if (!ctl.armed && gyro[k] > -5.0f && gyro[k] < 5.0f) rest[k] += (gyro[k] - rest[k]) * 0.002f;
                gyro[k] -= rest[k];
            }
        }
        rc_t now;
        __asm__("cpsid i");
        now = rc;
        uint32_t age = ms - rc_at;
        __asm__("cpsie i");
        control(&ctl, &now, rc_at != 0 && age < RC_LOST_MS && imu_ok[use], gyro, dt, pulse);
        for (int m = 0; m < 4; m++) TIM8->CCR[m] = pulse[m];

        if (turn % 100u == 0) {
            uint32_t mv = battery_mv();
            for (int k = 0; k < 2; k++) imu_ok[k] = imu_ok[k] && imu_get(&IMU[k], 0x0F) == IMU[k].id;      /* gone in flight: the other one takes over */
            set(GPIOC, 5, bec10(&bec, mv, ctl.armed));
            set(GPIOC, 13, !ctl.armed);
            set(GPIOC, 14, (turn / 500u) & 1u);
            uint32_t p = 0;
            if (baro && i2c_get(LPS22DF, 0x28, b, 3)) p = ((uint32_t)b[2] << 16 | (uint32_t)b[1] << 8 | b[0]) / 4096u;
            say("t="); num((int32_t)ms); say(" mV="); num((int32_t)mv); say(" hPa="); num((int32_t)p);
            say(" gyro="); for (int k = 0; k < 3; k++) { num((int32_t)gyro[k]); put(k < 2 ? ',' : ' '); }
            say("10V="); put(bec.on ? '1' : '0'); say(" armed="); put(ctl.armed ? '1' : '0');
            say(" motors="); for (int m = 0; m < 4; m++) { num(pulse[m]); put(m < 3 ? ',' : '\r'); }
            put('\n');
        }
    }
}
