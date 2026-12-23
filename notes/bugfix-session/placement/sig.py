import sys,re,glob,json,collections;sys.path[:0]=['/w','/s/aud_fab']
import kicad_mcp;from kicad_mcp import design_check as D
from types import SimpleNamespace as NS;from pathlib import Path
import kicad_mcp.app as A
sd=next(Path(p) for p in('/usr/share/kicad/symbols',) if Path(p).exists())
# every library symbol: which are taken as 'sends and takes nothing' with no signal pin
res=collections.defaultdict(list)
files=glob.glob(str(sd)+'/*.kicad_sym')+glob.glob(str(sd)+'/*/*.kicad_sym')
for f in files:
    p=Path(f);lib=p.parent.stem if p.parent.suffix=='.kicad_symdir' else p.stem
    if not re.match(r'(?i)device|diode|transistor|switch|mechanical|jumper|connector|battery',lib):continue
    t=open(f,encoding='utf-8').read()
    for m in re.finditer(r'\n\t\(symbol "([^"]+)"(.*?)(?=\n\t\(symbol "|\Z)',t,re.S):
        types=set(re.findall(r'\(pin (\w+) ',m[2]));ext=re.search(r'\(extends "([^"]+)"',m[2])
        full=(lib+':'+m[1]).upper()
        if D._NO_SIGNALS.match(full) and not types&set(D._SIGNAL_TYPES) and not D._LED_IN_IT.search(m[1].upper().removeprefix('LED')):
            res[lib].append(m[1]+(' <'+ext[1] if ext else ''))
for l,v in res.items():
    odd=[x for x in v if not re.match(r'(Conn_\d|SW_|R|C|L|D|Q|Screw_T|Barrel|TestP|Fuse|Solder|Jumper|Mount|1N|B[CZ]|2N)',x)]
    print(l,len(v),'other names:',odd[:70])
sch=Path('/tmp/n/b.kicad_sch');sch.parent.mkdir()
def left(nets,parts=None):return D._signal_parts(NS(parts=parts or {'J1':{'lib':'Connector_Generic:Conn_01x04','pins':{}}},nets={n:[] for n in nets}),sch)
for n in(['TX','RX'],['UART_TX'],['MISO','MOSI','SCK'],['CANH','CANL'],['CAN_H','CAN_L'],['RS485_A','RS485_B'],['SWDIO','SWCLK'],['ETH_TD+','ETH_TD-'],['/D+','/D-'],['HDMI_CLK_P','HDMI_CLK_N'],['LVDS_P1','LVDS_N1'],['I2S_BCK'],['PWM'],['CLK'],['SDA1','SCL1'],['VBAT+','VBAT-'],['ANT'],['DATA']): print('nets',n,'->',left(n) or 'NOTHING: "doesn\'t apply" allowed')
for l in('Battery_Management:X','Device:Antenna','Device:Crystal','Device:RotaryEncoder','Device:Speaker','Device:R_Potentiometer','Device:LED_RGB','Device:L_Coupled','Switch:SW_Rotary4x3','Jumper:X','Connector:Conn_01x06_Pin','Connector:Conn_Coaxial','Connector_Generic_MountingPin:Conn_01x04','Connector_Generic_Shielded:Conn_02x10'):
    print(l,'->',left(['A'],{'X1':{'lib':l,'pins':{'1':{'type':'passive','name':'1'}}}}) or 'taken as no signal')
