/* ATtiny85 at 8 MHz: timer 0 fast PWM on PB0, timer 1 PWM on PB4 from the 64 MHz PLL, and the ADC on PB3,
   whose reading sets timer 1's duty. PB2 low (INT0) switches timer 1 to 8 MHz / 4. */
#include <avr/io.h>
#include <avr/interrupt.h>
volatile uint16_t adc_code;
ISR(INT0_vect) { PLLCSR = 0; GTCCR = _BV(PWM1B) | _BV(COM1B1); TCCR1 = _BV(CS11) | _BV(CS10); }
int main(void) {
    DDRB = _BV(0) | _BV(4);
    PORTB = _BV(2);
    TCCR0A = _BV(COM0A1) | _BV(WGM01) | _BV(WGM00); TCCR0B = _BV(CS01); OCR0A = 199;    /* 8 MHz / 8 / 256 */
    PLLCSR = _BV(PLLE); while (!(PLLCSR & _BV(PLOCK))); PLLCSR |= _BV(PCKE);
    OCR1C = 249; GTCCR = _BV(PWM1B) | _BV(COM1B1); TCCR1 = _BV(CS10);                   /* 64 MHz / 250 */
    MCUCR |= _BV(ISC01); GIMSK = _BV(INT0); sei();
    ADMUX = 3; ADCSRA = _BV(ADEN) | 6;
    for (;;) {
        ADCSRA |= _BV(ADSC); while (ADCSRA & _BV(ADSC));
        adc_code = ADC;
        OCR1B = (uint32_t)adc_code * 250 / 1024;
    }
}
