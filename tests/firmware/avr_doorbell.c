/* A doorbell for tests/test_inside.py: the button's interrupt counts, the main loop lights the lamp and says so.
   BELL (0 or 1: PD2 or PD3) and LAMP (0 to 5: PB0 to PB5) come from the board that is drawn for it. */
#include <avr/interrupt.h>
#include <avr/io.h>
#include <util/delay.h>

static volatile uint8_t rings;

#if BELL
ISR(INT1_vect) { rings++; }
#else
ISR(INT0_vect) { rings++; }
#endif

static void say(const char *s)
{
    while (*s) {
        while (!(UCSR0A & _BV(UDRE0))) {}
        UDR0 = *s++;
    }
}

static void lamp(uint8_t on)
{
    if (on) PORTB |= _BV(LAMP);
    else PORTB &= ~_BV(LAMP);
}

int main(void)
{
    uint8_t seen = 0;
    DDRB = _BV(LAMP);
    PORTD = _BV(PD2 + BELL);
    EICRA = _BV(ISC01) | _BV(ISC11);
    EIMSK = _BV(BELL);
    UBRR0 = F_CPU / 16 / 9600 - 1;
    UCSR0B = _BV(TXEN0);
    sei();
    for (;;) {
        if (rings != seen) {
            seen = rings;
            lamp(seen & 1);
            say("ring\n");
        }
        _delay_ms(2);
    }
}
