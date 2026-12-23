from a1 import *
U='''static void p(char c){while(!(UCSR0A&32));UDR0=c;} static void s(const char*q){while(*q)p(*q++);} static void n(uint32_t v){char b[12];ultoa(v,b,10);s(b);p(' ');}
static void ui(void){UBRR0=8;UCSR0B=0x18;}
'''
# INT level, pin change, input capture, comparator, sleep, adc triggers, eeprom, nested, uart overflow & 7E1
src=H+U+'''
volatile uint16_t ov,c0,c1,pc; volatile uint32_t ms;
ISR(TIMER0_OVF_vect){ms++;} ISR(INT0_vect){c0++;} ISR(INT1_vect){c1++;} ISR(PCINT0_vect){pc++;} ISR(WDT_vect){ov++;}
int main(void){ ui(); TCCR0A=3;TCCR0B=3;TIMSK0=1; EICRA=_BV(ISC01)|_BV(ISC11)|_BV(ISC10); EIMSK=3; PORTD=0x0c; PORTB=1; PCICR=1; PCMSK0=1; sei();
 s("t "); n(TCNT1); 
 ADMUX=0x40; ADCSRA=0x87|0x40; while(ADCSRA&0x40); TCCR1B=1; uint16_t a=TCNT1; ADCSRA|=0x40; while(ADCSRA&0x40); uint16_t b=TCNT1; n(b-a); n(ADC); ADMUX=0xc0|14; ADCSRA|=0x40; while(ADCSRA&0x40); n(ADC); ADMUX=0x4e; ADCSRA|=0x40; while(ADCSRA&0x40); n(ADC);
 a=TCNT1; eeprom_write_byte((uint8_t*)5,0x42); eeprom_busy_wait(); TCCR1B=3; n(eeprom_read_byte((uint8_t*)5)); n(eeprom_read_byte((uint8_t*)6));
 TCNT1=0; eeprom_write_byte((uint8_t*)7,1); eeprom_busy_wait(); n(TCNT1*4UL);
 s("\\r\\nwait "); uint32_t m=ms; while(ms-m<100); n(c0); n(c1); n(pc);
 // power down with wdt interrupt 1 s
 MCUSR=0; cli(); WDTCSR=_BV(WDCE)|_BV(WDE); WDTCSR=_BV(WDIE)|_BV(WDP2)|_BV(WDP1); sei(); m=ms; set_sleep_mode(SLEEP_MODE_PWR_DOWN); _delay_ms(1); sleep_mode(); wdt_disable(); n(ms-m); n(ov);
 while(!(UCSR0A&0x80)); n(UDR0); n(UCSR0A&0x1c);
 PINB=0x20; DDRB=0x20;
 s("done "); 
 UCSR0C=0x24; _delay_ms(1); p('A'); p('B'); _delay_ms(1);
 for(;;){PINB=0x20;_delay_ms(5);} }
'''
w=A(avr("m",src)); w.set({},{"PC0":2.5}); w.run(.03,.001)
for i in range(4): w.set({"PD2":0,"PD3":0,"PB0":0}); w.run(.002,.001); w.set({"PD2":1,"PD3":1,"PB0":1}); w.run(.002,.001)
w.run(1.5); w.uart(b"xyz","usart0"); w.run(.5); print(w.txt); print(w.notes,w.faults); e=[t for p,t,l in w.edges if p=="PB5"]; print([round((b-a)*1e3,3) for a,b in zip(e[3:],e[4:])][:5]); w.close()
