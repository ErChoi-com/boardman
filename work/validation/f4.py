from quick import *
from f1 import F,BASE,T,R,nc
from kicad_mcp.firmware import check_firmware_pins
from kicad_mcp.signals import check_signals
import copy
fw=ROOT/'pins.json'; fw.write_text(json.dumps(T.PINS))
G={n:F[n] for n in F if n.split()[0] in('0','1','4','24')}
G['nrst']=F['24 nrst grounded']
for n,(f,a) in G.items():
    s,d=from_net(f(BASE)); r=check_firmware_pins(s,str(fw)); print('==',n); J({k:r[k] for k in r if k in('passed','findings','failures','warnings','errors','issues','ok','checked')},1800)
