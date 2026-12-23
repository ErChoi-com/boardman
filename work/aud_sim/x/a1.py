from r import *
def avr(name,src,mcu="atmega328p",hz=16000000):
    c=D/f"{name}.c"; c.write_text(src); o=D/f"{name}.elf"; subprocess.run(["avr-gcc",f"-mmcu={mcu}",f"-DF_CPU={hz}UL","-Os",str(c),"-o",str(o)],check=True); return str(o)
def A(elf,chip="atmega328p",hz=16e6,names=None,**k):
    names=names or [f"P{p}{i}" for p in ("BCD" if chip=="atmega328p" else "B") for i in range(8)]
    return W(elf,chip=chip,names=names,**({"osc_hz":hz,"ckdiv8":False,"avcc":5.0,"aref":None}|k))
H='''#include <avr/io.h>
#include <avr/interrupt.h>
#include <avr/sleep.h>
#include <avr/wdt.h>
#include <avr/eeprom.h>
#include <util/delay.h>
#include <stdlib.h>
'''
if __name__=="__main__":
  # every timer mode, both outputs
  import itertools
  def meas(setup,expect,t=.05,chip="atmega328p",hz=16e6,osc=None):
    w=A(avr("t",H+"int main(void){"+setup+"for(;;);}",chip,int(hz)),chip,osc or hz); r=w.run(t)
    for pin,(f,d) in expect.items():
        q=r["pins"][pin]; got=(q.get("hz"),q.get("duty")) if "hz" in q else (0,q["level"])
        ok=(abs(got[0]-f)<=1e-3*max(f,1) and abs(got[1]-d)<2e-3)
        print("ok " if ok else "BAD",pin,q.get("af"),"got",got,"want",(f,d),setup[:90])
    if w.faults or w.notes: print(w.notes,w.faults)
    w.close()
  M=16e6
  meas("DDRD=0x60;OCR0A=100;OCR0B=30;TCCR0A=_BV(COM0A1)|_BV(COM0B1)|3;TCCR0B=3;",{"PD6":(M/64/256,101/256),"PD5":(M/64/256,31/256)})
  meas("DDRD=0x60;OCR0A=100;OCR0B=30;TCCR0A=_BV(COM0A1)|_BV(COM0A0)|_BV(COM0B1)|1;TCCR0B=2;",{"PD6":(M/8/510,1-100/255),"PD5":(M/8/510,30/255)})
  meas("DDRD=0x60;OCR0A=100;OCR0B=30;TCCR0A=_BV(COM0A0)|_BV(COM0B1)|1;TCCR0B=_BV(WGM02)|2;",{"PD6":(M/8/400,.5),"PD5":(M/8/200,30/100)})
  meas("DDRD=0x60;OCR0A=99;OCR0B=30;TCCR0A=_BV(COM0A0)|_BV(COM0B1)|3;TCCR0B=_BV(WGM02)|2;",{"PD6":(M/8/200,.5),"PD5":(M/8/100,31/100)})
  meas("DDRB=6;ICR1=39999;OCR1A=3000;OCR1B=4000;TCCR1A=_BV(COM1A1)|_BV(COM1B1)|2;TCCR1B=_BV(WGM13)|_BV(WGM12)|2;",{"PB1":(50,3001/40000),"PB2":(50,4001/40000)},.2)
  meas("DDRB=6;ICR1=1000;OCR1A=300;OCR1B=400;TCCR1A=_BV(COM1A1)|_BV(COM1B1);TCCR1B=_BV(WGM13)|1;",{"PB1":(8000,.3),"PB2":(8000,.4)})
  meas("DDRB=6;ICR1=1000;OCR1A=300;OCR1B=400;TCCR1A=_BV(COM1A1)|_BV(COM1B1)|2;TCCR1B=_BV(WGM13)|1;",{"PB1":(8000,.3),"PB2":(8000,.4)})
  meas("DDRB=6;OCR1A=1999;OCR1B=1999;TCCR1A=_BV(COM1A0)|_BV(COM1B0);TCCR1B=_BV(WGM12)|1;",{"PB1":(4000,.5),"PB2":(4000,.5)})
  meas("DDRB=6;OCR1A=511;OCR1B=100;TCCR1A=_BV(COM1A1)|_BV(COM1B1)|3;TCCR1B=_BV(WGM12)|1;",{"PB1":(M/1024,.5),"PB2":(M/1024,101/1024)})
  meas("DDRB=6;OCR1A=128;OCR1B=100;TCCR1A=_BV(COM1A1)|_BV(COM1B1)|1;TCCR1B=3;",{"PB1":(M/64/510,128/255),"PB2":(M/64/510,100/255)})
  meas("DDRB=8;DDRD=8;OCR2A=100;OCR2B=30;TCCR2A=_BV(COM2A1)|_BV(COM2B1)|3;TCCR2B=4;",{"PB3":(M/64/256,101/256),"PD3":(M/64/256,31/256)})
  meas("DDRB=8;DDRD=8;OCR2A=0;OCR2B=255;TCCR2A=_BV(COM2A1)|_BV(COM2B1)|3;TCCR2B=3;",{"PB3":(M/32/256,1/256),"PD3":(0,1)})
  meas("DDRB=6;ICR1=39999;OCR1A=3000;TCCR1A=_BV(COM1A1);TCCR1B=_BV(WGM13)|2;",{"PB1":(M/8/80000-0,3000/40000-1e-9)},.5)
  # tiny85
  T=8e6
  meas("DDRB=0x13;OCR0A=100;OCR0B=30;TCCR0A=_BV(COM0A1)|_BV(COM0B1)|3;TCCR0B=2;",{"PB0":(T/8/256,101/256),"PB1":(T/8/256,31/256)},chip="attiny85",hz=T)
  meas("DDRB=0x13;OCR1C=199;OCR1A=50;OCR1B=100;TCCR1=_BV(PWM1A)|_BV(COM1A1)|3;GTCCR=_BV(PWM1B)|_BV(COM1B1);",{"PB1":(T/4/200,50/200),"PB4":(T/4/200,100/200)},chip="attiny85",hz=T)
  meas("PLLCSR=2;_delay_us(100);while(!(PLLCSR&1));PLLCSR|=4;DDRB=0x13;OCR1C=255;OCR1A=128;TCCR1=_BV(PWM1A)|_BV(COM1A1)|1;",{"PB1":(250000,128/256)},chip="attiny85",hz=T)
  meas("CLKPR=0x80;CLKPR=0;DDRB=0x13;OCR0A=100;TCCR0A=_BV(COM0A0)|2;TCCR0B=2;",{"PB0":(T/8/202,.5)},chip="attiny85",hz=T)
