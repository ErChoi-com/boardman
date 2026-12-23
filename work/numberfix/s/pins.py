import sys; sys.path.insert(0,'.')
from kicad_mcp import schematic as SC
import re
for lib,n in (("Driver_Motor","DRV8833PW"),("Interface_UART","MAX3232"),("Regulator_Linear","AMS1117-3.3"),("MCU_ST_STM32F1","STM32F103C8Tx")):
    t=open(f"/usr/share/kicad/symbols/{lib}.kicad_sym").read(); i=t.index(f'(symbol "{n}"'); b=t[i:i+60000]; e=b.find('\n\t(symbol "',10); b=b[:e]
    m=re.search(r'extends "([^"]+)"',b[:400])
    if m: i=t.index(f'(symbol "{m[1]}"'); b=t[i:]; b=b[:b.find('\n\t(symbol "',10)]
    print(n,[(x[2],x[1],x[0]) for x in re.findall(r'\(pin (\w+) \w+.*?\(name "([^"]*)".*?\(number "([^"]*)"',b,re.S)][:52])
