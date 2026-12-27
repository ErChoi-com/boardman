/* A first firmware: says that it runs, lists the parts that answer on each I2C bus, blinks the LEDs, tells of the
   buttons and returns what is typed. Replace it with your own; boardman never writes over this file. */
#include "board.h"

#ifdef CONSOLE
static void print(const char *text) { uart_write(CONSOLE, text); }
#else
static void print(const char *text) { (void)text; }     /* no serial port reaches a connector */
#endif

#if I2C_COUNT
static void list_parts(void)
{
    static const char *const names[] = I2C_NAMES;
    for (int bus = 0; bus < I2C_COUNT; bus++) {
        print(names[bus]);
        print(":");
        for (uint8_t address = 0x08; address < 0x78; address++) {
            char text[] = " 0x00";
            if (!i2c_transfer(bus, address, NULL, 0, NULL, 0))
                continue;
            text[3] = "0123456789ABCDEF"[address >> 4];
            text[4] = "0123456789ABCDEF"[address & 15];
            print(text);
        }
        print("\r\n");
    }
}
#endif

int main(void)
{
    board_init();
    print(BOARD_NAME " ready\r\n");
#if I2C_COUNT
    list_parts();
#endif
#if LED_COUNT
    static const uint8_t leds[] = LED_PINS;
    uint32_t blinked = millis();
#endif
#if BUTTON_COUNT
    static const uint8_t buttons[] = BUTTON_PINS;
    static const char *const names[] = BUTTON_NAMES;
    bool was[BUTTON_COUNT] = {false};
#endif
    for (;;) {
#if LED_COUNT
        if (millis() - blinked >= 250) {
            blinked += 250;
            for (unsigned i = 0; i < LED_COUNT; i++)
                pin_toggle(leds[i]);
        }
#endif
#if BUTTON_COUNT
        for (unsigned i = 0; i < BUTTON_COUNT; i++) {
            bool now = pin_read(buttons[i]);
            if (now != was[i]) {
                was[i] = now;
                print(names[i]);
                print(now ? " pressed\r\n" : " released\r\n");
                delay_ms(5);            /* its contacts bounce */
            }
        }
#endif
#ifdef CONSOLE
        int c = uart_read(CONSOLE);
        if (c >= 0) {
            char text[] = {(char)c, 0};
            print(text);
        }
#endif
    }
}
