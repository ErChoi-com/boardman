from raw import *
from h import _n
import pcbnew,math
from kicad_mcp.copper_check import check_copper
from kicad_mcp.sync import sync_pcb_from_schematic
from kicad_mcp.highspeed import net_lengths
MM=1000000
V2=lambda x,y: pcbnew.VECTOR2I(round(x*MM),round(y*MM))
H='Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical'
def board(build,arc=False):
    s=raw({'J1':('Connector_Generic:Conn_01x02','A',H),'J2':('Connector_Generic:Conn_01x02','B',H)},{'+3V3':['J1.1','J2.1'],'GND':['J1.2','J2.2']})
    p=s.replace('.kicad_sch','.kicad_pcb'); sync_pcb_from_schematic(s,p)
    b=pcbnew.LoadBoard(p)
    for r,x in (('J1',10),('J2',60)): b.FindFootprintByReference(r).SetPosition(V2(x,20))
    N={n:b.FindNet(n) for n in ('+3V3','GND')}
    def t(net,l,a,c,w):
        k=pcbnew.PCB_TRACK(b); k.SetStart(V2(*a)); k.SetEnd(V2(*c)); k.SetWidth(round(w*MM)); k.SetLayer(l); k.SetNet(N[net]); b.Add(k)
    def via(net,a,dia=.6,dr=.3):
        k=pcbnew.PCB_VIA(b); k.SetPosition(V2(*a)); k.SetWidth(round(dia*MM)); k.SetDrill(round(dr*MM)); k.SetNet(N[net]); b.Add(k)
    build(b,t,via,N)
    for a,c in (((0,0),(80,0)),((80,0),(80,60)),((80,60),(0,60)),((0,60),(0,0))):
        g=pcbnew.PCB_SHAPE(b); g.SetShape(pcbnew.SHAPE_T_SEGMENT); g.SetStart(V2(*a)); g.SetEnd(V2(*c)); g.SetLayer(pcbnew.Edge_Cuts); g.SetWidth(100000); b.Add(g)
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(p,b); return s,p
F,B=pcbnew.F_Cu,pcbnew.B_Cu
def b1(b,t,via,N):
    t('+3V3',F,(10,20),(30,20),.25); via('+3V3',(30,20)); t('+3V3',B,(30,20),(60,20),.5)
    t('GND',B,(10,22.54),(10,30),1); t('GND',B,(10,30),(60,30),1); t('GND',B,(60,30),(60,22.54),1)
it={'rails':{'+3V3':3.3},'loads':{'+3V3':{'J2':1.0}},'copper':{'feeds':{'+3V3':'J1','GND':'J1'},'temp_rise_c':10},'ambient_c_max':40}
s,p=board(b1)
r=check_copper(s,it); J(r['drops']); J([ (f['check'],f['item'][:12],f['value'],f['limit'],f['ok']) for f in r['findings']]); J(r['needs']); J(r['settings']); J(net_lengths(p))
rho=1.724e-8*(1+.00393*(50-20)); th=.035e-3
hand=rho*(.020/(.25e-3*th)+.030/(.5e-3*th)); A=math.pi/4*(.3**2-.25**2)*1e-6; hv=rho*(1.6-.07)*1e-3/A
g=rho*.06492/(1e-3*th); print('hand rail',hand+hv,'gnd',rho*(7.46*2+50)*1e-3/(1e-3*th),'total',hand+hv+rho*64.92e-3/(1e-3*th))
def zone(b,net,l,pts,N):
    z=pcbnew.ZONE(b); z.SetLayer(l); z.SetNet(N[net]); o=z.Outline(); o.NewOutline()
    for q in pts: o.Append(V2(*q))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL); z.SetMinThickness(250000); b.Add(z)
def b2(b,t,via,N):
    t('+3V3',F,(10,20),(60,20),1)
    # ground bar 5 mm wide from x=10 to 60, y 22.54 centred with pads full connection
    zone(b,'GND',B,((9,21.8),(61,21.8),(61,24.8),(9,24.8)),N)
s,p=board(b2); r=check_copper(s,it); J(r['drops']); J(r['nets']); J([(f['check'],f['item'][:12],f['value'],f['limit'],f['ok']) for f in r['findings']]);J(r['needs'])
print('hand gnd bar approx (48.3 mm x 3 mm + spreading)',rho*(50/3)/th, 'rail',rho*50/1/th)
def b3(b,t,via,N):  # break
    t('+3V3',F,(10,20),(30,20),1); t('+3V3',F,(30.2,20),(60,20),.05); zone(b,'GND',B,((1,1),(79,1),(79,59),(1,59)),N)
s,p=board(b3); r=check_copper(s,it); J([(f['check'],f['item'],f['value'],f['ok']) for f in r['findings']])
def b4(b,t,via,N):  # thin neck: 0.1mm x 30mm at 3A
    t('+3V3',F,(10,20),(30,20),1); t('+3V3',F,(30,20),(31,20),.1);t('+3V3',F,(31,20),(60,20),1); zone(b,'GND',B,((1,1),(79,1),(79,59),(1,59)),N)
s,p=board(b4); r=check_copper(s,it); J([(f['check'],f['item'],f['value'],f['limit'],f['ok']) for f in r['findings']]); J(r['passed'])
