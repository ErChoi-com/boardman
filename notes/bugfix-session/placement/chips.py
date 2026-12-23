import sys;sys.path[:0]=['/w','/w/tests'];import kicad_mcp,json;from kicad_mcp import firmware as F;from pathlib import Path
class B:mcu='U1'
f=Path('/tmp/p.json')
def t(named,*parts):
    B.part_names=list(parts);f.write_text(json.dumps({'mcu':named,'pins':{}}))
    try:r=F._refuse_other_chip(B,str(f));return 'let through'+(', SAID' if r else ' silently')
    except ValueError:return 'REFUSED'
import inspect
f407=('STM32F407VGT6','STM32F407VGTx');f072=('STM32F072C8T6','STM32F072C8Tx');m328=('ATmega328P-AU','ATmega328P-A');pb=('ATmega328PB-AU','ATmega328PB-A');u4=('ATmega32U4-AU','ATmega32U4-A');n52=('nRF52840','nRF52840');wb=('STM32WB55CGU6','STM32WB55CGUx');l4r=('STM32L4R5ZIT6','STM32L4R5ZITx');t85=('ATtiny85-20PU','ATtiny85-20P')
for want,n,p in [('ok','STM32F4DISCOVERY',f407),('refuse','STM32F4DISCOVERY',f072),('refuse','nRF5340',n52),('refuse','nRF5340_xxAA_Application',n52),('ok','nRF52840 1MB',n52),('refuse','ATmega328PB',m328),('ok','ATmega328PB',pb),('?','ATmega328P',pb),('ok','ATmega 32U4',u4),('ok','ATmega 328P',m328),('refuse','ATmega 32U4',m328),
('ok','ATmega328P 16MHz',m328),('ok','ATmega328 16MHz',m328),('ok','ATtiny85 8MHz',t85),('ok','STM32F4 168MHz',f407),('ok','STM32F4 1MB',f407),('ok','STM32F407 168MHz',f407),('ok','STM32F4 Discovery',f407),('ok','STM32 F407',f407),('ok','NUCLEO-F072RB',f072),('ok','STM32F0DISCOVERY',f072),('ok','STM32F072 DISCO',f072),('ok','BLUEPILL_F103C8',f407),
('refuse','STM32WBA52CGU6',wb),('refuse','STM32WLE5CCU6',wb),('ok','STM32WB55CG',wb),('ok','STM32L4R5ZI',l4r),('refuse','STM32L4S5ZI',l4r),('refuse','STM32L476RG',l4r),('refuse','STM32H7B0VB',f407),('refuse','STM32F411',f407),('said','nRF52',n52),('said','nRF54L15',n52),('refuse','nRF9160',n52),('refuse','ESP32-S3',f407),('said','STM32F405/407',f407),('?','STM32F405/415',f407),('ok','ATmega48/88/168/328',m328),('refuse','ATmega48/88/168',m328),('said','',f407)]:
    r=t(n,*p);print(f'{"  " if (want=="ok" and r.startswith("let") or want=="refuse" and r=="REFUSED" or want=="said" and ("SAID" in r or not n)) else "!!"} want {want:7s} {n!r:28s} on {p[0]:16s} {r}  {sorted(F._chip_lines(n))}')
# debug unit order
L=Path('/tmp/l.log')
import re
print('NOTHING_THERE',F.NOTHING_THERE.pattern[:200]);print('DEBUG_UNIT',F.DEBUG_UNIT, 'ALWAYS_REAL',F.ALWAYS_REAL)
