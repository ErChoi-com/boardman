from h import *
import os,time,shutil,pcbnew,subprocess,re,traceback
from kicad_mcp.design_check import check_board
from kicad_mcp.fab import fab_package
from kicad_mcp import app
SRC=Path('/repo/examples/gamepad-two-stick/board'); NM='gamepad'
if len(sys.argv)>1 and sys.argv[1]=='good': SRC=Path('/v/good/p'); NM='sensenode'
MM=1000000
def V2(x,y): return pcbnew.VECTOR2I(int(x*MM),int(y*MM))
def track(b,net,layer,x1,y1,x2,y2,w=.2):
    t=pcbnew.PCB_TRACK(b); t.SetStart(V2(x1,y1)); t.SetEnd(V2(x2,y2)); t.SetWidth(int(w*MM)); t.SetLayer(layer)
    if net: t.SetNet(b.FindNet(net))
    b.Add(t); return t
def bb(b): x=b.GetBoardEdgesBoundingBox(); return [v/MM for v in (x.GetLeft(),x.GetTop(),x.GetRight(),x.GetBottom())]
def sig(b):  # a signal net's longest track
    ts=[t for t in b.GetTracks() if t.GetClass()=='PCB_TRACK' and t.GetNetname() and 'GND' not in t.GetNetname()]
    return max(ts,key=lambda t:t.GetLength())
def none(b): pass
def unroute(b): b.Delete(sig(b))
def silk(b):
    fp=max(b.GetFootprints(),key=lambda f:f.GetPadCount()); p=list(fp.Pads())[0]
    t=pcbnew.PCB_TEXT(b); t.SetText('HELLO'); t.SetLayer(pcbnew.F_SilkS); t.SetPosition(p.GetPosition()); t.SetTextSize(V2(1,1)); t.SetTextThickness(150000); b.Add(t)
def edge(b):
    x0,y0,x1,y1=bb(b); track(b,None,pcbnew.B_Cu,x0+.15,(y0+y1)/2-1,x0+.15,(y0+y1)/2+1,.2)
def gndpin(b):
    # isolate one GND pad of the main IC: no-connect zone, delete tracks/vias touching
    fp=max(b.GetFootprints(),key=lambda f:f.GetPadCount())
    for p in fp.Pads():
        if p.GetNetname().endswith('GND'):
            p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_NONE)
            for t in [t for t in b.GetTracks() if t.GetNetname()==p.GetNetname() and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd()))]: b.Delete(t)
            print('   isolated',fp.GetReference(),p.GetNumber()); break
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
def offboard(b):
    fp=b.FindFootprintByReference('C1'); x0,y0,x1,y1=bb(b); fp.SetPosition(V2(x1+10,y1+10))
def overlap(b):
    a,c=b.FindFootprintByReference('C1'),b.FindFootprintByReference('C2'); a.SetPosition(c.GetPosition()+V2(.3,.3))
def narrow(b):
    sig(b).SetWidth(90000)
def nozone(b):
    for z in list(b.Zones()): b.Delete(z)
def unfilled(b):
    for z in b.Zones(): z.UnFill()
def stale(b):
    # move a via through an old fill: add a track of another net across the pour w/o refilling
    x0,y0,x1,y1=bb(b); s=sig(b); track(b,s.GetNetname(),pcbnew.B_Cu,x0+2,y0+3,x0+12,y0+3,.3)
def missing(b): b.Delete(b.FindFootprintByReference('C1'))
def extra(b):
    f=pcbnew.FOOTPRINT(b.FindFootprintByReference('C1')); f.SetReference('C99'); b.Add(f); f.SetPosition(V2(bb(b)[0]+3,bb(b)[1]+3))
def swapnets(b):
    fp=max(b.GetFootprints(),key=lambda f:f.GetPadCount()); ps=[p for p in fp.Pads() if p.GetNetname() and 'GND' not in p.GetNetname() and 'unconn' not in p.GetNetname()]
    a,c=ps[3],ps[5]; na,nc=a.GetNet(),c.GetNet(); a.SetNet(nc); c.SetNet(na); print('   swapped',a.GetNumber(),c.GetNumber(),a.GetNetname(),c.GetNetname())
def openoutline(b):
    g=[d for d in b.GetDrawings() if d.GetLayer()==pcbnew.Edge_Cuts]; b.Delete(g[0])
def smallvia(b):
    v=[t for t in b.GetTracks() if t.GetClass()=='PCB_VIA'][0]; v.SetDrill(150000); v.SetWidth(300000)
def short(b):
    s=sig(b); ps=[p for f in b.GetFootprints() for p in f.Pads() if p.GetNetname().endswith('GND') and p.IsOnLayer(pcbnew.F_Cu)]
    p=ps[0].GetPosition(); track(b,s.GetNetname(),pcbnew.F_Cu,p.x/MM-1,p.y/MM,p.x/MM+1,p.y/MM,.2)
def tinysilk(b):
    t=pcbnew.PCB_TEXT(b); x=bb(b); t.SetText('REV A'); t.SetLayer(pcbnew.F_SilkS); t.SetPosition(V2(x[0]+4,x[1]+4)); t.SetTextSize(V2(.3,.3)); t.SetTextThickness(40000); b.Add(t)
def wrongval(b): b.FindFootprintByReference('R1').SetValue('999k')
def wrongfp(b):
    r=b.FindFootprintByReference('R1'); n=pcbnew.FootprintLoad('/usr/share/kicad/footprints/Resistor_SMD.pretty','R_1206_3216Metric'); n.SetFPID(pcbnew.LIB_ID('Resistor_SMD','R_1206_3216Metric'))
    n.SetReference('R1'); n.SetValue(r.GetValue()); n.SetPosition(r.GetPosition()); n.SetPath(r.GetPath())
    for p in n.Pads(): p.SetNet(r.FindPadByNumber(p.GetNumber()).GetNet())
    b.Delete(r); b.Add(n)
def flip(b):
    f=b.FindFootprintByReference('C1'); f.Flip(f.GetPosition(),pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
M={f.__name__:f for f in (none,unroute,silk,edge,gndpin,offboard,overlap,narrow,nozone,unfilled,stale,missing,extra,swapnets,openoutline,smallvia,short,tinysilk,wrongval,wrongfp,flip)}
def kdrc(pcb):
    o=pcb.with_name('k.json'); subprocess.run(['kicad-cli','pcb','drc','--format','json','--severity-all','--schematic-parity','-o',str(o),str(pcb)],capture_output=True)
    r=json.loads(o.read_text()); from collections import Counter
    return {k:dict(Counter((v['type'],v['severity'][0]) for v in r.get(k,[]))) for k in ('violations','unconnected_items','schematic_parity')}
def go(name,base):
    d=ROOT/f'{NM}_{name}'; shutil.copytree(SRC,d); shutil.rmtree(d/'fab',ignore_errors=True)
    pcb=d/f'{NM}.kicad_pcb'; b=pcbnew.LoadBoard(str(pcb)); M[name](b); pcbnew.SaveBoard(str(pcb),b); del b
    t0=time.time(); c=check_board(str(d),skip=['erc','voltages','design','worst_case','stress','signals','analog','drawing']+([] if os.environ.get('CU') else ['copper']))
    r={'f':c['failures'],'w':[w for s in c['sections'].values() for w in s['warnings']]}
    t1=time.time(); g=fab_package(str(pcb)); print('   t',name,round(t1-t0),round(time.time()-t1),flush=True); r['fab']=[x['code']+': '+x['why'] for x in g.get('blocked_by',[])] or ['OK']
    r['kd']=kdrc(pcb); return r
if __name__=='__main__':
    want=[a for a in sys.argv[2:]] or list(M); base=go('none',None); J(base,6000)
    for n in want:
        if n=='none': continue
        try: r=go(n,base)
        except Exception: print('=====',n,traceback.format_exc()[-600:],flush=True); continue
        print('=====',n)
        for k in 'fw':
            for x in r[k]:
                if x not in base[k]: print('  +'+k,x[:260])
        if r['fab']!=base['fab']: print('  fab',[x[:260] for x in r['fab']])
        else: print('  fab same')
        for k in r['kd']:
            dd={a:v for a,v in r['kd'][k].items() if base['kd'][k].get(a)!=v}
            if dd: print('  kicad',k,dd)
        sys.stdout.flush()
