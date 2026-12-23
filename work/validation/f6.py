import f1
from f3 import *
F={
'40 CC1 and CC2 tied to one 5.1k':(lambda t: re.sub(r'^CC2: .*\n','',re.sub(r'^CC2~GND.*\n','',re.sub(r'^R1-R2 ','R1 ',re.sub(r'^(CC1: .*)$',r'\1 J1.CC2',t,flags=re.M),flags=re.M),flags=re.M),flags=re.M),{}),
'4c tx-tx':(R((r'^J2 ','U4 Interface_USB:CH340C CH340C Package_SO:SOIC-16_3.9x9.9mm_P1.27mm\nC20 C 100n 0402\nJ2 '),(r'U1\.PA9 J2','U1.PA9 U4.TXD J2'),(r'U1\.PA10 J2','U1.PA10 U4.RXD J2'),(r'U2\.VOUT','U2.VOUT U4.VCC'),(r'^GND: ','V3: U4.V3 C20.1\nGND: C20.2 U4.GND '),nc('U4.UD+ U4.UD- U4.7 U4.8 U4.~{CTS} U4.~{DSR} U4.~{RI} U4.~{DCD} U4.~{DTR} U4.~{RTS} U4.R232')),{}),
}
print([l for l in BASE.splitlines() if 'CC' in l])
loop(F)
