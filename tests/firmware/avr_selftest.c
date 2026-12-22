/* What tracewright's AVR simulator adds to avr8js, seen from firmware. ATmega328P at 16 MHz; one line per check,
   the expected values are in tests/test_fwsim_avr.py. PD2 (INT0) and PB0 (pin change) are driven from outside. */
#include <avr/io.h>
#include <avr/eeprom.h>
#include <avr/interrupt.h>
#include <avr/sleep.h>
#include <avr/wdt.h>
#include <stdio.h>
#include <util/delay.h>

static int put(char c, FILE *f) { (void)f; while (!(UCSR0A & _BV(UDRE0))); UDR0 = c; return 0; }
static FILE out = FDEV_SETUP_STREAM(put, 0, _FDEV_SETUP_WRITE);
static volatile uint16_t int0s, pcints, wdts, adcs, t0s, t1s;
static uint8_t boots __attribute__((section(".noinit")));

ISR(INT0_vect) { int0s++; }
ISR(PCINT0_vect) { pcints++; }
ISR(WDT_vect) { wdts++; }
ISR(ADC_vect) { adcs++; }
ISR(TIMER0_OVF_vect) { t0s++; }
ISR(TIMER1_COMPA_vect) { t1s++; }

int main(void) {
    uint8_t why = MCUSR;
    MCUSR = 0;
    wdt_disable();
    UBRR0L = 16; UCSR0A = _BV(U2X0); UCSR0B = _BV(TXEN0) | _BV(RXEN0);      /* 115200, 2.1 % fast */
    stdout = &out;
    boots = (why & _BV(PORF)) ? 1 : boots + 1;
    printf("boot %u por %u wdr %u\n", boots, !!(why & _BV(PORF)), !!(why & _BV(WDRF)));
    if (boots > 1) {
        printf("tccr1b %u eeprom %02x\n", TCCR1B, eeprom_read_byte((uint8_t *)7));
        for (;;);
    }
    eeprom_write_byte((uint8_t *)7, 0xA5);

    /* pull-ups: PB1 floats low, then reads its pull-up; PUD turns it off again */
    uint8_t a = !!(PINB & _BV(1));
    PORTB |= _BV(1); _delay_us(2);
    uint8_t b = !!(PINB & _BV(1));
    MCUCR |= _BV(PUD); _delay_us(2);
    uint8_t c = !!(PINB & _BV(1));
    MCUCR &= ~_BV(PUD); _delay_us(2);
    printf("pull %u %u %u\n", a, b, c);

    /* flags: clearing OCF1A must leave TOV1 set */
    TCCR1B = _BV(CS10); TCNT1 = 0xFFF0; OCR1A = 0xFFF8;
    _delay_us(4);
    uint8_t f1 = TIFR1 & 7;
    TIFR1 = _BV(OCF1A);
    printf("flags %u %u\n", f1 & (_BV(TOV1) | _BV(OCF1A)), TIFR1 & (_BV(TOV1) | _BV(OCF1A)));

    /* one conversion is 13 ADC clocks of 128 cycles once the ADC is warm: 1664 cycles */
    ADMUX = _BV(REFS0); ADCSRA = _BV(ADEN) | 7;
    ADCSRA |= _BV(ADSC); while (ADCSRA & _BV(ADSC));
    TCNT1 = 0; ADCSRA |= _BV(ADSC); while (ADCSRA & _BV(ADSC));
    uint16_t cyc = TCNT1;
    printf("adc %u cycles %u\n", ADC, cyc);

    /* free running: 9615 conversions a second, so about 96 in 10 ms */
    sei();
    ADCSRA |= _BV(ADATE) | _BV(ADIE) | _BV(ADSC);
    _delay_ms(10);
    ADCSRA = _BV(ADEN) | 7;
    printf("free %u\n", adcs);

    /* power-down for a 125 ms watchdog period: timer 0 (244 overflows a second) stands still meanwhile */
    TCCR0B = _BV(CS02); TIMSK0 = _BV(TOIE0);
    set_sleep_mode(SLEEP_MODE_PWR_DOWN);
    wdt_reset(); cli();
    WDTCSR = _BV(WDCE) | _BV(WDE); WDTCSR = _BV(WDIE) | _BV(WDP1) | _BV(WDP0);
    sei();
    t0s = 0;
    PORTD |= _BV(7); DDRD |= _BV(7);        /* PD7 high while asleep */
    while (!wdts) sleep_mode();
    PORTD &= ~_BV(7);
    uint16_t slept = t0s;
    wdt_disable();
    /* idle: the timer runs and its interrupts wake the chip: 25 of them take 102.4 ms */
    set_sleep_mode(SLEEP_MODE_IDLE);
    t0s = 0;
    PORTD |= _BV(6); DDRD |= _BV(6);
    while (t0s < 25) sleep_mode();
    PORTD &= ~_BV(6);
    TIMSK0 = 0;
    printf("sleep %u %u\n", slept, wdts);

    /* pins from outside */
    EICRA = _BV(ISC01); EIMSK = _BV(INT0); PCMSK0 = _BV(PCINT0); PCICR = _BV(PCIE0);
    printf("ready\n");
    while (!(UCSR0A & _BV(RXC0)));
    uint8_t got = UDR0;
    printf("int0 %u pcint %u got %c\n", int0s, pcints, got);

    wdt_enable(WDTO_15MS);
    for (;;);
}
