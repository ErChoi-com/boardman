/* The board's pins, serial ports and buses on an RP2040, through the Pico SDK. */
#define BOARD_TABLES
#include "board.h"

enum { INPUT, OUTPUT, ANALOG };
enum { NO_PULL, PULL_UP, PULL_DOWN };

#if PIN_COUNT
static const struct { uint8_t n, mode, pull, on, rest; } pins[] = {PIN_TABLE};
#endif
#if BUS_PIN_COUNT
static const struct { uint8_t n, function, pull; } bus_pins[] = {BUS_PIN_TABLE};
#endif

uint32_t millis(void) { return to_ms_since_boot(get_absolute_time()); }
void delay_ms(uint32_t ms) { sleep_ms(ms); }

#if PIN_COUNT
void pin_write(int pin, bool on) { gpio_put(pins[pin].n, on == pins[pin].on); }
void pin_toggle(int pin) { gpio_xor_mask(1u << pins[pin].n); }
bool pin_read(int pin) { return gpio_get(pins[pin].n) == pins[pin].on; }
#endif

#if UART_COUNT
static uart_inst_t *const uarts[] = {UART_TABLE};
void uart_write(int uart, const char *text) { uart_write_blocking(uarts[uart], (const uint8_t *)text, strlen(text)); }
int uart_read(int uart) { return uart_is_readable(uarts[uart]) ? uart_getc(uarts[uart]) : -1; }
#endif

#if I2C_COUNT
static i2c_inst_t *const i2cs[] = {I2C_TABLE};

bool i2c_transfer(int i2c, uint8_t address, const uint8_t *out, size_t n_out, uint8_t *in, size_t n_in)
{
    const uint32_t limit = 1000 + 100 * (n_out + n_in);     /* microseconds; a byte takes 90 */
    uint8_t nothing;
    if (!n_out && !n_in)                                    /* this chip can't send an address alone: read one byte */
        return i2c_read_timeout_us(i2cs[i2c], address, &nothing, 1, false, limit) == 1;
    if (n_out && i2c_write_timeout_us(i2cs[i2c], address, out, n_out, n_in > 0, limit) != (int)n_out)
        return false;
    return !n_in || i2c_read_timeout_us(i2cs[i2c], address, in, n_in, false, limit) == (int)n_in;
}
#endif

#if SPI_COUNT
static spi_inst_t *const spis[] = {SPI_TABLE};

bool spi_transfer(int spi, const uint8_t *out, uint8_t *in, size_t n)
{
    if (out && in)
        spi_write_read_blocking(spis[spi], out, in, n);
    else if (out)
        spi_write_blocking(spis[spi], out, n);
    else if (in)
        spi_read_blocking(spis[spi], 0, in, n);
    return true;
}
#endif

void board_init(void)
{
#if PIN_COUNT
    for (int i = 0; i < PIN_COUNT; i++) {
        if (pins[i].mode == ANALOG) {
            gpio_disable_pulls(pins[i].n);
            gpio_set_input_enabled(pins[i].n, false);
            continue;
        }
        gpio_init(pins[i].n);
        gpio_set_pulls(pins[i].n, pins[i].pull == PULL_UP, pins[i].pull == PULL_DOWN);
        if (pins[i].mode == OUTPUT) {
            gpio_put(pins[i].n, pins[i].rest);              /* before it drives: no pulse on the way */
            gpio_set_dir(pins[i].n, GPIO_OUT);
        }
    }
#endif
#if UART_COUNT
    for (int i = 0; i < UART_COUNT; i++)
        uart_init(uarts[i], BAUD);
#endif
#if I2C_COUNT
    for (int i = 0; i < I2C_COUNT; i++)
        i2c_init(i2cs[i], 100000);
#endif
#if SPI_COUNT
    for (int i = 0; i < SPI_COUNT; i++)
        spi_init(spis[i], SPI_HZ);
#endif
#if BUS_PIN_COUNT
    for (int i = 0; i < BUS_PIN_COUNT; i++) {
        gpio_set_function(bus_pins[i].n, (gpio_function_t)bus_pins[i].function);
        gpio_set_pulls(bus_pins[i].n, bus_pins[i].pull == PULL_UP, false);
    }
#endif
}
