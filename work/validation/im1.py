from ex1 import *
from kicad_mcp.calculators import calc_impedance,calc_width_for_impedance,layer_geometry,calc_trace_width
from kicad_mcp.pcb_models_stackup import set_stackup
from kicad_mcp.layout_checks import check_impedance
from kicad_mcp.highspeed import net_lengths
from kicad_mcp import diff_pairs as DP
def netted(p,layers,adds):
    b=mkboard(p,layers); N={}
    for n in ('SIG','GND','USB_D+','USB_D-'):
        N[n]=pcbnew.NETINFO_ITEM(b,n); b.Add(N[n])
    for net,lay,a,c,w in adds:
        t=pcbnew.PCB_TRACK(b); t.SetStart(V2(*a)); t.SetEnd(V2(*c)); t.SetWidth(round(w*MM)); t.SetLayer(lay); t.SetNet(N[net]); b.Add(t)
    return b,N
p=ROOT/'i4.kicad_pcb'; b,N=netted(p,4,[('SIG',pcbnew.In1_Cu,(105,60),(145,60),.15)]); pcbnew.SaveBoard(str(p),b)
print(set_stackup.__doc__[:900])
try: J(set_stackup(str(p),copper_layers=4,dielectrics=[{'thickness_mm':.2104,'er':4.5},{'thickness_mm':1.065,'er':4.5},{'thickness_mm':.2104,'er':4.5}]))
except Exception as e: print(repr(e))
J(layer_geometry(str(p),'In1.Cu')); J(calc_impedance(.15,board_path=str(p),layer='In1.Cu')); J(check_impedance(str(p),{'SIG':80})); J(calc_width_for_impedance(60,board_path=str(p),layer='In1.Cu'))
# 2 layer: no plane under the track at all
p=ROOT/'i2.kicad_pcb'; b,N=netted(p,2,[('SIG',pcbnew.F_Cu,(105,60),(145,60),2.9),('USB_D+',pcbnew.F_Cu,(105,70),(145,70),.8),('USB_D-',pcbnew.F_Cu,(105,70.95),(145,70.95),.8)])
g=pcbnew.PCB_ARC(b); g.SetStart(V2(120,80)); g.SetMid(V2(125,85)); g.SetEnd(V2(130,80)); g.SetWidth(200000); g.SetLayer(pcbnew.F_Cu); g.SetNet(N['GND']); b.Add(g)
pcbnew.SaveBoard(str(p),b)
J(check_impedance(str(p),{'SIG':50,'USB_D*':100})); J(net_lengths(str(p))); print('arc hand',math.pi*5)
try: J(net_lengths(str(p),['NOPE']))
except Exception as e: print(repr(e))
J(calc_trace_width(100,10,1)); J(calc_trace_width(5,150,1))
print([n for n in dir(DP) if n.startswith('check') or 'pair' in n])
