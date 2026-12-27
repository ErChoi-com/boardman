/* ATmega328P at 16 MHz on the test board of tests/test_fwsim_avr.py: PD6 (OC0A, 976.6 Hz) drives an RC filter
   that PC1 measures; the pot on PC0 sets the duty; PB1 (OC1A, 490.2 Hz) switches a motor; PB5 is an LED,
   lit while SW1 (PD2, internal pull-up) is held; SW2 (PD4) has only the board's pull-down. */
#include <avr/io.h>
#include <stdio.h>
#include <util/delay.h>
static int put(char c, FILE *f) { (void)f; while (!(UCSR0A & _BV(UDRE0))); UDR0 = c; return 0; }
static FILE out = FDEV_SETUP_STREAM(put, 0, _FDEV_SETUP_WRITE);
volatile uint8_t remote;                /* written from outside in a test */
static uint16_t adc(uint8_t ch) { ADMUX = _BV(REFS0) | ch; ADCSRA |= _BV(ADSC); while (ADCSRA & _BV(ADSC)); return ADC; }
int main(void) {
    UBRR0L = 8; UCSR0B = _BV(TXEN0) | _BV(RXEN0); stdout = &out;        /* 111111 baud: 115200 within 3.5 % */
    DDRD = _BV(6); DDRB = _BV(1) | _BV(5); PORTD = _BV(2);
    TCCR0A = _BV(COM0A1) | _BV(WGM01) | _BV(WGM00); TCCR0B = _BV(CS01) | _BV(CS00);
    TCCR1A = _BV(COM1A1) | _BV(WGM10); TCCR1B = _BV(CS11) | _BV(CS10);
    ADCSRA = _BV(ADEN) | 7;
    puts("ready");
    for (;;) {
        uint16_t pot = adc(0);
        OCR0A = pot >> 2; OCR1A = remote;
        uint32_t sum = 0;
        for (uint8_t i = 0; i < 64; i++) sum += adc(1);
        uint8_t sw1 = !(PIND & _BV(2)), sw2 = !!(PIND & _BV(4));
        if (sw1) PORTB |= _BV(5); else PORTB &= ~_BV(5);
        if (UCSR0A & _BV(RXC0)) printf("got %c\n", UDR0);
        printf("pot %u rc %u sw %u%u\n", pot, (uint16_t)(sum / 64), sw1, sw2);
    }
}
