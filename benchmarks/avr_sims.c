/* What benchmarks/avr_sims.py compares two AVR simulators with: ATmega328P at 16 MHz. */
#include <avr/io.h>
#include <avr/interrupt.h>
#include <avr/sleep.h>
#include <util/delay.h>
#include <stdio.h>

static int put(char c, FILE *f)
{
    (void)f;
    while (!(UCSR0A & _BV(UDRE0))) {}
    UDR0 = c;
    return 0;
}
static FILE out = FDEV_SETUP_STREAM(put, 0, _FDEV_SETUP_WRITE);

int main(void)
{
    UBRR0L = 8; UCSR0B = _BV(TXEN0); stdout = &out;                     /* 115200 baud */
    DDRD = _BV(6) | _BV(5); DDRB = _BV(3);
    TCCR0A = _BV(COM0A1) | _BV(COM0B1) | _BV(WGM01) | _BV(WGM00);       /* fast PWM: 16 MHz / 64 / 256 */
    TCCR0B = _BV(CS01) | _BV(CS00); OCR0A = 63; OCR0B = 255;            /* (63 + 1) / 256, and always high */
    TCCR2A = _BV(COM2A1) | _BV(WGM20); TCCR2B = _BV(CS22); OCR2A = 128; /* phase correct: 16 MHz / 64 / 510, 128 / 255 */
    TCCR1B = _BV(CS10);                                                 /* counts CPU cycles */
    ADMUX = _BV(REFS0); ADCSRA = _BV(ADEN) | 7;                         /* ADC clock: 16 MHz / 128 */
    ADCSRA |= _BV(ADSC);
    while (ADCSRA & _BV(ADSC)) {}                                       /* the first conversion is longer */
    TCNT1 = 0;
    ADCSRA |= _BV(ADSC);
    while (ADCSRA & _BV(ADSC)) {}
    uint16_t cycles = TCNT1;
    _delay_ms(50);
    printf("adc %u in %u\n", ADC, cycles);
    _delay_ms(5);
    cli(); sleep_enable();
    for (;;) sleep_cpu();
}
