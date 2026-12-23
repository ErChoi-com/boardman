import f1
from f3 import *
F={
'4b tx-tx, V3 on its own cap':(R((r'^J2 ','U4 Interface_USB:CH340C CH340C Package_SO:SOIC-16_3.9x9.9mm_P1.27mm\nC20 C 100n 0402\nJ2 '),(r'U1\.PA9 J2','U1.PA9 U4.TXD J2'),(r'U1\.PA10 J2','U1.PA10 U4.RXD J2'),(r'U2\.VOUT','U2.VOUT U4.VCC'),(r'^GND: ','V3: U4.V3 C20.1\nGND: C20.2 U4.GND '),nc('U4.UD+ U4.UD- U4.~{CTS} U4.~{DSR} U4.~{RI} U4.~{DCD} U4.~{DTR} U4.~{RTS} U4.R232 U4.~{OUT}/~{DTR}')),{}),
'24b nrst':(R((r'^GND: ','NRST: U1.NRST\nGND: SW1.1 C8.1 C8.2 R7.2 ' ),(r'^NRST: U1\.NRST R7\.2 SW1\.1$',''),(r'^NRST~GND: C8\n','')),{}),
'30 crystal caps 330p':(R((r'^(C10.*?)33p',r'\g<1>330p'),),{}),
'31 reg 5V->3V3 wrong part 5V':(R((r'AP2112K-3\.3 AP2112K-3\.3|^U2 AP2112K-3\.3','U2 AP2112K-5.0'),),{}),
}
print([l for l in BASE.splitlines() if l.startswith(('U','C1','C2','J1','I2C'))])
loop(F)
from kicad_mcp.signals import check_signals
for n in ('18 i2c pulled to 5V',):
    s,d=from_net(f1.F[n][0](BASE)); it=dict(d.get('intent') or {}); it.update(T.INTENT_ADD); r=check_signals(s,it); J(r,3500)
