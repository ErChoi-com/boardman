import sys,tempfile
from pathlib import Path
sys.path[:0]=['/a/wt','/a/wt/tests']
import pcbnew, _validation as V
from kicad_mcp import layout_checks as L, app
from kicad_mcp.pcb_models_stackup import set_stackup
from kicad_mcp.calculators import layer_geometry, impedance, differential, calc_impedance
from kicad_mcp.highspeed import net_lengths
W=Path(tempfile.mkdtemp()); n=[0]
def zone(b,layer,net,box):
    z=pcbnew.ZONE(b); z.SetLayer(layer); z.SetNet(b.FindNet(net)); o=z.Outline(); o.NewOutline()
    x0,y0,x1,y1=box
    for q in ((x0,y0),(x1,y0),(x1,y1),(x0,y1)): o.Append(V.xy(*q))
    b.Add(z); return z
FULL=(100.5,50.5,149.5,89.5)
def go(name,plant,targets,layers=4,nets=("SIG","GND","+3V3","USB_D+","USB_D-"),stack=((1,.2),(2,1.1),(3,.2)),fill=True,tol=10):
    n[0]+=1; p=W/f'{n[0]}.kicad_pcb'
    b=V.new_board(p,nets,layers); plant(b)
    if fill: pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(str(p),b); app.forget()
    if stack: set_stackup(str(p),copper_layers=layers,dielectrics=[{"index":i,"thickness_mm":h,"epsilon_r":4.5} for i,h in stack])
    try: r=L.check_impedance(str(p),targets,tol)
    except Exception as e: print('##',name,'EXC',type(e).__name__,e); return p
    print('##',name,'|',r['passed'],r['status'],[(f['net'],f['layer'],f['kind'],f['gap_mm'],f['length_mm'],f['z_ohm'],f['ok']) for f in r['findings']],r['not_checked'],r.get('assumed'),flush=True); return p
F,I1,I2,B=pcbnew.F_Cu,pcbnew.In1_Cu,pcbnew.In2_Cu,pcbnew.B_Cu
T=lambda b,net,l,a,c,w:V.track(b,net,l,a,c,w)
S2=((1,1.53),)
for w in (2.9,1.2): go(f'2-layer {w} mm over B.Cu GND, GND pour on F.Cu too',lambda b:(T(b,"SIG",F,(105,60),(145,60),w),zone(b,B,"GND",FULL),zone(b,F,"GND",FULL)),{"SIG":50},layers=2,stack=S2)
go('2-layer pair w pour',lambda b:(T(b,"USB_D+",F,(105,60),(145,60),.8),T(b,"USB_D-",F,(105,60.95),(145,60.95),.8),zone(b,B,"GND",FULL),zone(b,F,"GND",FULL)),{"USB_*":90},layers=2,stack=S2)
b=pcbnew.LoadBoard(str(W/'1.kicad_pcb')); 
for z in b.Zones(): print(pcbnew.BOARD.GetStandardLayerName(z.GetFirstLayer()),'clearance',z.GetLocalClearance(),'min',z.GetMinThickness()/1e6, 'own',b.GetDesignSettings().m_MinClearance/1e6)
go('stack two sheets 3/6',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL)),{"SIG":50})
