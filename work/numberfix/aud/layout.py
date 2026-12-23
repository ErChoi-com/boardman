import sys,tempfile
from pathlib import Path
sys.path[:0]=['/repo','/repo/tests']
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
p=go('F over In1',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL)),{"SIG":50})
go('F over In1, unfilled',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL)),{"SIG":50},fill=False)
go('F over In1 with coplanar GND 0.15 beside',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL),zone(b,F,"GND",FULL)),{"SIG":50})
go('F over In1, plane slot 2mm wide crossing',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",(100.5,50.5,124,89.5)),zone(b,I1,"GND",(126,50.5,149.5,89.5))),{"SIG":50})
go('two slots .4mm',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",(100.5,50.5,124,89.5)),zone(b,I1,"GND",(124.4,50.5,149.5,89.5))),{"SIG":50})
go('track along plane edge: centre just over it',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",(100.5,50.5,149.5,60.02))),{"SIG":50})
go('plane is another signal pour strip .2 wide beside',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"+3V3",(100.5,59.7,149.5,60.3))),{"SIG":50})
go('row of via holes: track passes between, plane missing entirely',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",(100.5,70,149.5,89.5)),[V.via(b,"GND",(105+i,60.6)) for i in range(41)]),{"SIG":50})
go('row of via holes every 1.6 mm, slot from merged antipads',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL),[V.via(b,"+3V3",(115+.8*i,60)) for i in range(0)],[V.via(b,"+3V3",(115+.9*i,60.55)) for i in range(20)]),{"SIG":50})
go('inner In1 between F and In2',lambda b:(T(b,"SIG",I1,(105,60),(145,60),.15),zone(b,F,"GND",FULL),zone(b,I2,"GND",FULL)),{"SIG":50})
go('inner In1 only In2',lambda b:(T(b,"SIG",I1,(105,60),(145,60),.15),zone(b,I2,"GND",FULL)),{"SIG":50})
go('pair close, over In1',lambda b:(T(b,"USB_D+",F,(105,60),(145,60),.25),T(b,"USB_D-",F,(105,60.4),(145,60.4),.25),zone(b,I1,"GND",FULL)),{"USB_*":90})
go('pair overlapping tracks',lambda b:(T(b,"USB_D+",F,(105,60),(145,60),.25),T(b,"USB_D-",F,(105,60.2),(145,60.2),.25),zone(b,I1,"GND",FULL)),{"USB_*":90})
go('pair, different widths',lambda b:(T(b,"USB_D+",F,(105,60),(145,60),.2),T(b,"USB_D-",F,(105,60.5),(145,60.5),.5),zone(b,I1,"GND",FULL)),{"USB_*":90})
go('pair where only the long segment half is coupled',lambda b:(T(b,"USB_D+",F,(105,60),(145,60),.25),T(b,"USB_D-",F,(105,60.4),(126,60.4),.25),T(b,"USB_D-",F,(126,60.4),(126,75),.25),T(b,"USB_D-",F,(126,75),(145,75),.25),zone(b,I1,"GND",FULL)),{"USB_*":90})
go('target pattern matches nothing',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL)),{"RF_IN":50})
go('one of two targets matches nothing',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL)),{"RF_IN":50,"SIG":50})
def arc(b):
    a=pcbnew.PCB_ARC(b); a.SetStart(V.xy(110,60)); a.SetMid(V.xy(120,70)); a.SetEnd(V.xy(130,60)); a.SetWidth(1000000); a.SetLayer(F); a.SetNet(b.FindNet("SIG")); b.Add(a)
go('SIG: good track plus a 1 mm wide arc',lambda b:(T(b,"SIG",F,(105,60),(110,60),.36),arc(b),zone(b,I1,"GND",FULL)),{"SIG":50})
go('SIG as an arc only',lambda b:(arc(b),zone(b,I1,"GND",FULL)),{"SIG":50})
go('2-layer no stackup',lambda b:(T(b,"SIG",F,(105,60),(145,60),2.9),zone(b,B,"GND",FULL)),{"SIG":50},layers=2,stack=None)
q=go('pair gaps',lambda b:(T(b,"USB_D+",F,(105,60),(145,60),.25),T(b,"USB_D-",F,(105,60.4),(145,60.4),.25)),{"USB_*":90})
print(net_lengths(str(q)))
for a in (["USB_D+","NOPE"],["USB_D+","SIG"],[""],[]):
    try: print(a,net_lengths(str(q),a)['nets'])
    except Exception as e: print(a,type(e).__name__,e)
q=go('uncoupled 3mm',lambda b:(T(b,"USB_D+",F,(105,60),(145,60),.25),T(b,"USB_D-",F,(105,63),(145,63),.25)),{"USB_*":90}); print(net_lengths(str(q))['pairs'])
for l in ("F.Cu","In1.Cu","In2.Cu","B.Cu"): print(l,layer_geometry(str(p),l))
for k in ('microstrip','diff_microstrip'):
    print(calc_impedance(.15,k,board_path=str(p),layer="In1.Cu",spacing_mm=.1 if 'diff' in k else None))
