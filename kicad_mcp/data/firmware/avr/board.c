/* The board's pins, serial port and buses on an ATmega328P or ATtiny85, with avr-libc's names.
   Timer 0 counts the milliseconds, so its two PWM outputs are not free. */
#define BOARD_TABLES
#include "board.h"
#include <avr/interrupt.h>
#include <avr/power.h>
#include <util/atomic.h>

enum { INPUT, OUTPUT, ANALOG };
enum { NO_PULL, PULL_UP };

#if PIN_COUNT
static const struct { volatile uint8_t *port; uint8_t n, mode, pull, on, rest; } pins[] = {PIN_TABLE};
#define DDR(port) (*((port) - 1))                   /* PINx, DDRx and PORTx follow each other */
#define PIN(port) (*((port) - 2))
#endif
static volatile uint32_t ticks;

ISR(TIMER0_COMPA_vect) { ticks++; }

uint32_t millis(void)
{
    uint32_t now;
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { now = ticks; }
    return now;
}

void delay_ms(uint32_t ms)
{
    uint32_t from = millis();
    while (millis() - from <= ms) {}
}

#if PIN_COUNT
static void level(int pin, bool high)
{
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
        if (high)
            *pins[pin].port |= 1 << pins[pin].n;
        else
            *pins[pin].port &= ~(1 << pins[pin].n);
    }
}

void pin_write(int pin, bool on) { level(pin, on == pins[pin].on); }
void pin_toggle(int pin) { PIN(pins[pin].port) = 1 << pins[pin].n; }
bool pin_read(int pin) { return (PIN(pins[pin].port) >> pins[pin].n & 1) == pins[pin].on; }
#endif

#if UART_COUNT
void uart_write(int uart, const char *text)
{
    (void)uart;
    for (; *text; text++) {
        while (!(UCSR0A & 1 << UDRE0)) {}
        UDR0 = *text;
    }
}

int uart_read(int uart)
{
    (void)uart;
    return UCSR0A & 1 << RXC0 ? UDR0 : -1;
}
#endif

#if I2C_COUNT
#define TWI_START 0x08
#define TWI_AGAIN 0x10
#define TWI_WRITE_ACK 0x18
#define TWI_DATA_ACK 0x28
#define TWI_READ_ACK 0x40

static uint8_t twi(uint8_t bits)                    /* one step on the bus: its status, 0 when nothing came of it */
{
    uint32_t from = millis();
    TWCR = 1 << TWINT | 1 << TWEN | bits;
    while (!(TWCR & 1 << TWINT))
        if (millis() - from > 25)
            return 0;
    return TWSR & 0xF8;
}

static bool address_part(uint8_t address, uint8_t read)
{
    uint8_t status = twi(1 << TWSTA);
    if (status != TWI_START && status != TWI_AGAIN)
        return false;
    TWDR = address << 1 | read;
    return twi(0) == (read ? TWI_READ_ACK : TWI_WRITE_ACK);
}

bool i2c_transfer(int i2c, uint8_t address, const uint8_t *out, size_t n_out, uint8_t *in, size_t n_in)
{
    bool ok = true;
    (void)i2c;
    if (n_out || !n_in) {
        ok = address_part(address, 0);
        for (size_t i = 0; ok && i < n_out; i++) {
            TWDR = out[i];
            ok = twi(0) == TWI_DATA_ACK;
        }
    }
    if (ok && n_in) {
        ok = address_part(address, 1);
        for (size_t i = 0; ok && i < n_in; i++) {
            ok = twi(i + 1 < n_in ? 1 << TWEA : 0) != 0;
            in[i] = TWDR;
        }
    }
    TWCR = 1 << TWINT | 1 << TWEN | 1 << TWSTO;
    for (uint32_t from = millis(); TWCR & 1 << TWSTO && millis() - from <= 2;) {}      /* a start before the stop is out is lost */
    return ok;
}
#endif

#if SPI_COUNT
bool spi_transfer(int spi, const uint8_t *out, uint8_t *in, size_t n)
{
    (void)spi;
    for (size_t i = 0; i < n; i++) {
        SPCR |= 1 << MSTR;                          /* a low on its own select pin, where that is an input, has ended the master's work */
        if (!(SPCR & 1 << MSTR))
            return false;
        (void)SPSR;                                 /* that low leaves the end-of-byte flag up: read both to clear it */
        (void)SPDR;
        SPDR = out ? out[i] : 0;
        for (uint32_t from = millis(); !(SPSR & 1 << SPIF);)
            if (millis() - from > 10)
                return false;
        if (!(SPCR & 1 << MSTR))
            return false;
        uint8_t got = SPDR;
        if (in)
            in[i] = got;
    }
    return true;
}
#endif

void board_init(void)
{
    clock_prescale_set(clock_div_1);                /* a new chip divides its clock by 8 */
    TCCR0A = 1 << WGM01;
#if F_CPU < 2000000
    TCCR0B = 1 << CS01;
    OCR0A = (F_CPU / 8 + 500) / 1000 - 1;
#elif F_CPU <= 16384000
    TCCR0B = 1 << CS01 | 1 << CS00;
    OCR0A = (F_CPU / 64 + 500) / 1000 - 1;
#else
    TCCR0B = 1 << CS02;
    OCR0A = (F_CPU / 256 + 500) / 1000 - 1;
#endif
#ifdef TIMSK0
    TIMSK0 = 1 << OCIE0A;
#else
    TIMSK = 1 << OCIE0A;
#endif
#if PIN_COUNT
    for (int i = 0; i < PIN_COUNT; i++) {
        if (pins[i].mode == OUTPUT) {
            level(i, pins[i].rest);                 /* before it drives: no pulse on the way */
            DDR(pins[i].port) |= 1 << pins[i].n;
        } else if (pins[i].pull == PULL_UP)
            *pins[i].port |= 1 << pins[i].n;
    }
#endif
    BUS_PINS                                        /* pull-ups where the board has none, and what SPI drives */
#if UART_COUNT
    UBRR0 = (F_CPU / 4 / BAUD - 1) / 2;
    UCSR0A = 1 << U2X0;
    UCSR0C = 1 << UCSZ01 | 1 << UCSZ00;
    UCSR0B = 1 << RXEN0 | 1 << TXEN0;
#endif
#if I2C_COUNT                                       /* 100 kHz, or as near as a slow clock gets */
    TWBR = F_CPU / 100000 > 36 ? (F_CPU / 100000 - 16) / 2 : 10;
    TWCR = 1 << TWEN;
#endif
#if SPI_COUNT
    SPCR = 1 << SPE | 1 << MSTR | SPI_RATE;
    SPSR = SPI_TWICE;
#endif
    sei();
}
