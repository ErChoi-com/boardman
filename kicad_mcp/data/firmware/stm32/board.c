/* The board's pins, serial ports and buses on an STM32, with the registers' names from ST's own header (vendor/).
   The chip runs on its internal oscillator, which needs nothing on the board. SysTick counts the milliseconds. */
#define BOARD_TABLES
#include "board.h"

enum { INPUT, OUTPUT, ALTERNATE, ANALOG };          /* as GPIOx_MODER has them */
enum { NO_PULL, PULL_UP, PULL_DOWN };               /* as GPIOx_PUPDR */

#if PIN_COUNT
static const struct { GPIO_TypeDef *port; uint8_t n, mode, pull, on, rest; } pins[] = {PIN_TABLE};
#endif
#if BUS_PIN_COUNT
static const struct { GPIO_TypeDef *port; uint8_t n, mode, pull, af, open_drain; } bus_pins[] = {BUS_PIN_TABLE};
#endif
static volatile uint32_t ticks;

void SysTick_Handler(void) { ticks++; }
uint32_t millis(void) { return ticks; }

void delay_ms(uint32_t ms)
{
    uint32_t from = ticks;
    while (ticks - from <= ms) {}
}

#if PIN_COUNT || BUS_PIN_COUNT
static void setup(GPIO_TypeDef *port, unsigned n, unsigned mode, unsigned pull, unsigned af, bool open_drain)
{
#ifdef GPIO_CRL_MODE                                /* STM32F1: four bits a pin */
    unsigned bits = mode == ANALOG ? 0x0 : mode == INPUT ? (pull ? 0x8 : 0x4) : (mode == ALTERNATE ? 0x9 : 0x1) | (open_drain ? 0x4 : 0);
    volatile uint32_t *cr = n < 8 ? &port->CRL : &port->CRH;
    (void)af;
    if (mode == INPUT && pull)
        port->BSRR = 1u << (pull == PULL_UP ? n : n + 16);
    *cr = (*cr & ~(0xFu << n % 8 * 4)) | bits << n % 8 * 4;
#else
    if (open_drain)
        port->OTYPER |= 1u << n;
    port->PUPDR = (port->PUPDR & ~(3u << n * 2)) | pull << n * 2;
    port->OSPEEDR |= 1u << n * 2;
    port->AFR[n / 8] = (port->AFR[n / 8] & ~(0xFu << n % 8 * 4)) | af << n % 8 * 4;
    port->MODER = (port->MODER & ~(3u << n * 2)) | mode << n * 2;
#endif
}
#endif

#if PIN_COUNT
static void level(int pin, bool high) { pins[pin].port->BSRR = 1u << (pins[pin].n + (high ? 0 : 16)); }
void pin_write(int pin, bool on) { level(pin, on == pins[pin].on); }
void pin_toggle(int pin) { pin_write(pin, (pins[pin].port->ODR >> pins[pin].n & 1) != pins[pin].on); }
bool pin_read(int pin) { return (pins[pin].port->IDR >> pins[pin].n & 1) == pins[pin].on; }
#endif

#if UART_COUNT
static USART_TypeDef *const uarts[] = {UART_TABLE};
#ifdef USART_SR_TXE                                 /* STM32F1 and F4 */
#define STATUS SR
#define SEND DR
#define RECEIVE DR
#else
#define STATUS ISR
#define SEND TDR
#define RECEIVE RDR
#endif
enum { RECEIVED = 1 << 5, ROOM = 1 << 7 };          /* RXNE and TXE, the same bits on each */

void uart_write(int uart, const char *text)
{
    for (; *text; text++) {
        while (!(uarts[uart]->STATUS & ROOM)) {}
        uarts[uart]->SEND = (uint8_t)*text;
    }
}

int uart_read(int uart) { return uarts[uart]->STATUS & RECEIVED ? (int)(uarts[uart]->RECEIVE & 0xFF) : -1; }
#endif

#if I2C_COUNT
static I2C_TypeDef *const i2cs[] = {I2C_TABLE};
static uint32_t patience;                           /* a part that holds the bus for more milliseconds is given up on */
enum { SHORT = 2, LONG = 25 };                      /* when only asked whether it is there, and otherwise */

#ifdef I2C_SR1_SB                                   /* STM32F1 and F4 */
static bool wait(I2C_TypeDef *i2c, uint32_t flag)
{
    for (uint32_t from = ticks; !(i2c->SR1 & flag);)
        if (i2c->SR1 & (I2C_SR1_AF | I2C_SR1_ARLO | I2C_SR1_BERR) || ticks - from > patience)
            return false;
    return true;
}

static bool address_part(I2C_TypeDef *i2c, uint8_t address, unsigned read)
{
    i2c->CR1 = (i2c->CR1 & ~I2C_CR1_STOP) | I2C_CR1_START | I2C_CR1_ACK;
    if (!wait(i2c, I2C_SR1_SB))
        return false;
    i2c->DR = (unsigned)address << 1 | read;
    return wait(i2c, I2C_SR1_ADDR);
}

bool i2c_transfer(int bus, uint8_t address, const uint8_t *out, size_t n_out, uint8_t *in, size_t n_in)
{
    I2C_TypeDef *i2c = i2cs[bus];
    bool ok = true;
    patience = n_out || n_in ? LONG : SHORT;
    if (n_out || !n_in) {
        ok = address_part(i2c, address, 0);
        (void)i2c->SR2;                             /* read after SR1: lets the bus go on */
        for (size_t i = 0; ok && i < n_out; i++) {
            i2c->DR = out[i];
            ok = wait(i2c, I2C_SR1_BTF);
        }
    }
    bool reads = ok && n_in;
    if (reads) {
        ok = address_part(i2c, address, 1);
        if (ok && n_in == 1)
            i2c->CR1 &= ~I2C_CR1_ACK;
        (void)i2c->SR2;
        for (size_t i = 0; ok && i < n_in; i++) {
            if (i + 1 == n_in)                      /* before the last byte is in: refuse more, and stop */
                i2c->CR1 = (i2c->CR1 & ~I2C_CR1_ACK) | I2C_CR1_STOP;
            ok = wait(i2c, I2C_SR1_RXNE);
            in[i] = (uint8_t)i2c->DR;
        }
    }
    if (!ok || !reads) {
        i2c->SR1 = 0;                               /* the error flags */
        i2c->CR1 |= I2C_CR1_STOP;
    }                                               /* CR1 is not to be written before the stop is on the bus */
    for (uint32_t from = ticks; i2c->SR2 & I2C_SR2_BUSY && ticks - from <= patience;) {}
    return ok;
}

static void i2c_setup(I2C_TypeDef *i2c)             /* 100 kHz */
{
    i2c->CR1 = I2C_CR1_SWRST;
    i2c->CR1 = 0;
    i2c->CR2 = CPU_HZ / 1000000;
    i2c->CCR = CPU_HZ / 200000;
    i2c->TRISE = CPU_HZ / 1000000 + 1;
    i2c->CR1 = I2C_CR1_PE;
}
#else
static bool wait(I2C_TypeDef *i2c, uint32_t flag)
{
    for (uint32_t from = ticks; !(i2c->ISR & (flag | I2C_ISR_NACKF));)
        if (i2c->ISR & (I2C_ISR_ARLO | I2C_ISR_BERR) || ticks - from > patience)
            return false;
    return !(i2c->ISR & I2C_ISR_NACKF);
}

bool i2c_transfer(int bus, uint8_t address, const uint8_t *out, size_t n_out, uint8_t *in, size_t n_in)
{
    I2C_TypeDef *i2c = i2cs[bus];
    uint32_t to = (uint32_t)address << 1;
    bool ok = n_out < 256 && n_in < 256;
    if (!ok)
        return false;
    patience = n_out || n_in ? LONG : SHORT;
    if (n_out || !n_in) {
        i2c->CR2 = to | (uint32_t)n_out << I2C_CR2_NBYTES_Pos | I2C_CR2_START | (n_in ? 0 : I2C_CR2_AUTOEND);
        for (size_t i = 0; ok && i < n_out; i++) {
            ok = wait(i2c, I2C_ISR_TXIS);
            i2c->TXDR = out[i];
        }
        ok = ok && wait(i2c, n_in ? I2C_ISR_TC : I2C_ISR_STOPF);
    }
    if (ok && n_in) {
        i2c->CR2 = to | (uint32_t)n_in << I2C_CR2_NBYTES_Pos | I2C_CR2_RD_WRN | I2C_CR2_START | I2C_CR2_AUTOEND;
        for (size_t i = 0; ok && i < n_in; i++) {
            ok = wait(i2c, I2C_ISR_RXNE);
            in[i] = (uint8_t)i2c->RXDR;
        }
        ok = ok && wait(i2c, I2C_ISR_STOPF);
    }
    for (uint32_t from = ticks; !ok && !(i2c->ISR & I2C_ISR_STOPF) && ticks - from <= patience;) {}   /* it stops by itself after a refusal */
    i2c->ICR = I2C_ICR_STOPCF | I2C_ICR_NACKCF | I2C_ICR_BERRCF | I2C_ICR_ARLOCF;
    if (!ok) {                                      /* start clean, whatever went wrong */
        i2c->CR1 &= ~I2C_CR1_PE;
        (void)i2c->CR1;
        i2c->CR1 |= I2C_CR1_PE;
    }
    return ok;
}

static void i2c_setup(I2C_TypeDef *i2c)             /* 100 kHz: counted in steps of a quarter microsecond */
{
    i2c->TIMINGR = (CPU_HZ / 4000000 - 1) << I2C_TIMINGR_PRESC_Pos | 0x4u << I2C_TIMINGR_SCLDEL_Pos | 0x2u << I2C_TIMINGR_SDADEL_Pos
                 | 0x0Fu << I2C_TIMINGR_SCLH_Pos | 0x13u << I2C_TIMINGR_SCLL_Pos;
    i2c->CR1 = I2C_CR1_PE;
}
#endif
#endif

#if SPI_COUNT
static SPI_TypeDef *const spis[] = {SPI_TABLE};

static bool spi_wait(SPI_TypeDef *spi, uint32_t flag)     /* a byte takes some 10 us: false when the port stands still */
{
    for (uint32_t from = ticks; !(spi->SR & flag);)
        if (ticks - from > 10)
            return false;
    return true;
}

#ifdef SPI_CFG1_DSIZE                               /* STM32H7 */
static void spi_setup(SPI_TypeDef *spi)
{
    spi->CFG1 = 7u << SPI_CFG1_DSIZE_Pos | SPI_DIVIDER << SPI_CFG1_MBR_Pos;
    spi->CR1 = SPI_CR1_SSI;
    spi->CFG2 = SPI_CFG2_SSM | SPI_CFG2_AFCNTR | SPI_CFG2_MASTER;
}

bool spi_transfer(int bus, const uint8_t *out, uint8_t *in, size_t n)
{
    SPI_TypeDef *spi = spis[bus];
    bool ok = true;
    for (size_t i = 0; ok && i < n; i++) {
        spi->CR2 = 1;
        spi->CR1 |= SPI_CR1_SPE;
        spi->CR1 |= SPI_CR1_CSTART;
        *(volatile uint8_t *)&spi->TXDR = out ? out[i] : 0;
        ok = spi_wait(spi, SPI_SR_RXP);
        uint8_t got = *(volatile uint8_t *)&spi->RXDR;
        ok = ok && spi_wait(spi, SPI_SR_EOT);
        spi->IFCR = SPI_IFCR_EOTC | SPI_IFCR_TXTFC;
        spi->CR1 &= ~SPI_CR1_SPE;
        if (in)
            in[i] = got;
    }
    return ok;
}
#else
static void spi_setup(SPI_TypeDef *spi)
{
#ifdef SPI_CR2_FRXTH
    spi->CR2 = 7u << SPI_CR2_DS_Pos | SPI_CR2_FRXTH;    /* eight bits, and told of each byte */
#endif
    spi->CR1 = SPI_CR1_MSTR | SPI_CR1_SSM | SPI_CR1_SSI | SPI_DIVIDER << SPI_CR1_BR_Pos;
    spi->CR1 |= SPI_CR1_SPE;
}

bool spi_transfer(int bus, const uint8_t *out, uint8_t *in, size_t n)
{
    SPI_TypeDef *spi = spis[bus];
    for (size_t i = 0; i < n; i++) {
        if (!spi_wait(spi, SPI_SR_TXE))
            return false;
        *(volatile uint8_t *)&spi->DR = out ? out[i] : 0;
        if (!spi_wait(spi, SPI_SR_RXNE))
            return false;
        uint8_t got = *(volatile uint8_t *)&spi->DR;
        if (in)
            in[i] = got;
    }
    return true;
}
#endif
#endif

void board_init(void)
{
#ifdef STM32L0                                      /* it starts on a 2 MHz oscillator: to the 16 MHz one */
    FLASH->ACR |= FLASH_ACR_LATENCY;
    RCC->CR |= RCC_CR_HSION;
    while (!(RCC->CR & RCC_CR_HSIRDY)) {}
    RCC->CFGR = (RCC->CFGR & ~RCC_CFGR_SW) | RCC_CFGR_SW_HSI;
    while ((RCC->CFGR & RCC_CFGR_SWS) != RCC_CFGR_SWS_HSI) {}
#endif
    SysTick_Config(CPU_HZ / 1000);
    BOARD_CLOCKS
#if PIN_COUNT
    for (int i = 0; i < PIN_COUNT; i++) {
        if (pins[i].mode == OUTPUT)
            level(i, pins[i].rest);                 /* before it drives: no pulse on the way */
        setup(pins[i].port, pins[i].n, pins[i].mode, pins[i].pull, 0, false);
        if (pins[i].mode == OUTPUT)
            level(i, pins[i].rest);                 /* again: Renode's STM32F1 forgets a level set before */
    }
#endif
#if BUS_PIN_COUNT
    for (int i = 0; i < BUS_PIN_COUNT; i++)
        setup(bus_pins[i].port, bus_pins[i].n, bus_pins[i].mode, bus_pins[i].pull, bus_pins[i].af, bus_pins[i].open_drain);
#endif
#if UART_COUNT
    for (int i = 0; i < UART_COUNT; i++) {
        uarts[i]->BRR = (CPU_HZ + BAUD / 2) / BAUD;
        uarts[i]->CR1 = USART_CR1_TE | USART_CR1_RE | USART_CR1_UE;
    }
#endif
#if I2C_COUNT
    for (int i = 0; i < I2C_COUNT; i++)
        i2c_setup(i2cs[i]);
#endif
#if SPI_COUNT
#ifdef RCC_D2CCIP1R_SPI123SEL_2                     /* STM32H7: SPI1 to 3 run on PLL1 after reset, which is off: to the oscillator */
    RCC->D2CCIP1R = (RCC->D2CCIP1R & ~RCC_D2CCIP1R_SPI123SEL) | RCC_D2CCIP1R_SPI123SEL_2;
#endif
    for (int i = 0; i < SPI_COUNT; i++)
        spi_setup(spis[i]);
#endif
}
