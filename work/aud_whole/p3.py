import sys, json, shutil, re, time
from pathlib import Path
sys.path[:0]=['/repo','/w']
v=sys.argv[1]
import pcbnew
from kicad_mcp import design_check as D, fab as F, cli_tools as C, app, panelize as PZ, pcb_models_stackup as ST, rules as RU, routing as RT
G='/repo/examples/gamepad-two-stick/board'
def cp(n,src=G):
    d=Path('/tmp/p3')/n; shutil.rmtree(d,ignore_errors=True); shutil.copytree(src,d); return d
def run(t,f,show=lambda r:r):
    t0=time.time()
    try: r=show(f())
    except Exception as e: r='EXC '+type(e).__name__+': '+str(e)[:400]
    print(v,t,round(time.time()-t0),json.dumps(r,default=str)[:1500],flush=True)
fb=lambda r:{'ok':r['ok'],'b':[(b['code'],b['why'][:300]) for b in r.get('blocked_by',[])],'nc':r.get('not_checked'),'chk':r.get('board',{}).get('fab_limits')}
Q=['erc','voltages','design','worst_case','stress','signals','analog','drawing']
co=lambda r:{'st':(r['passed'],r.get('status')),'pcb':r['sections']['pcb'],'copper':{k:x for k,x in r['sections']['copper'].items() if k!='drops'}}
d=cp('stale'); b=str(d/'gamepad.kicad_pcb')
run('base cb',lambda:D.check_board(str(d),skip=Q),co)
B=pcbnew.LoadBoard(b)
# a small ground pour hole: move one short track on a layer with a pour by 0.4 mm
t=sorted([t for t in B.GetTracks() if t.Type()==pcbnew.PCB_VIA_T and t.GetNetname()!='GND'],key=lambda t:t.GetPosition().x)[3]
print('via',t.GetNetname(),t.GetPosition())
nv=t.Duplicate() if False else pcbnew.PCB_VIA(B); nv.SetPosition(pcbnew.VECTOR2I(t.GetPosition().x+300000,t.GetPosition().y)); nv.SetWidth(t.GetWidth(pcbnew.F_Cu)); nv.SetDrill(t.GetDrillValue()); nv.SetNet(t.GetNet()); B.Remove(t); B.Add(nv)
B.Save(b)
run('stale cb',lambda:D.check_board(str(d),skip=Q),co); run('stale fab',lambda:F.fab_package(b,waive=['unsourced']),fb)
run('fill',lambda:RT.fill_zones(b)); run('filled fab',lambda:F.fab_package(b,waive=['unsourced']),fb)
# panel
d=cp('panel'); b=str(d/'gamepad.kicad_pcb')
import inspect; print(inspect.signature(PZ.panelize))
run('panel',lambda:PZ.panelize(b,out_path=str(d/'panel.kicad_pcb'),rows=1,cols=2) if 'out_path' in inspect.signature(PZ.panelize).parameters else PZ.panelize(b,str(d/'panel.kicad_pcb'),1,2))
run('panel fab',lambda:F.fab_package(str(d/'panel.kicad_pcb'),assembly=False,waive=['unsourced']),fb)
# stackup with copper with no thickness
d=cp('stk'); b=str(d/'gamepad.kicad_pcb'); 
run('stack',lambda:ST.get_stackup_layers(b),lambda r:(r['has_stackup'],r['copper_layers'],r['layers'][:4]))
tx=Path(b).read_text(); i=tx.find('(stackup'); print('stackup',i)
