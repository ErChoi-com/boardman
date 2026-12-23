src=open('/s/aud_fab/lim/p.py').read().split('P=pcbnew\n')[0]+'P=pcbnew\n';exec(src)
import re,math,kicad_mcp.cli_tools as C
from kicad_mcp.app import load_footprint,load
real=C.run_drc
from kicad_mcp.app import save as _sv
def kicad_save(b,p):
    _sv(b,p)
OTH=[c for c in F.CHECKS if c!='fab_limits']
k=0
def case(name,mk,waive,L=2):
    global k;k+=1;pcb,b=_bare(W,L,None,f'c{k}');mk(b);D=b.GetDesignSettings();D.m_MinClearance=1000;D.m_ViasMinAnnularWidth=1000;D.m_HoleClearance=1000;D.m_CopperEdgeClearance=1000;D.m_NetSettings.GetDefaultNetclass().SetClearance(iu(.02));b.Save(pcb);kicad_save(b,pcb);forget(pcb)
    h=lambda:{str(f.relative_to(Path(pcb).parent)):hashlib.md5(f.read_bytes()).hexdigest() for f in Path(pcb).parent.rglob('*') if f.is_file()}
    a=h()
    try:
        r0=_call(F.fab_package,pcb,assembly=False,waive=OTH);z=h()
        r=_call(F.fab_package,pcb,assembly=False,waive=[*OTH,*(f'fab_limits:{x}' for x in waive)])
        print('###',name,'waive',waive,'\n  before:',[x['why'][-600:] for x in r0.get('blocked_by',[])],'\n  after ok=',r['ok'],[x['why'].split('as errors: ')[-1][:500] for x in r.get('blocked_by',[])],'\n  accepted',[x['why'][:500] for x in r['accepted'] if x['code']=='fab_limits'] if 'accepted' in r else None,'files',len({q for q in a|z if a.get(q)!=z.get(q)}),flush=True)
    except Exception as e: print('### EXC',name,type(e).__name__,e,flush=True)
thin=lambda b,ref,x,ring=.15,**kw:_pads(b,ref,x,20,[(PTH,1+2*ring,1.0,0,ref+'n')])
pcb,bb=_bare(W,2,None,'dbg');[p.SetOffset(_at(.23,0)) for p in list(_pads(bb,'Q1',20,20,[(PTH,1.3,1.0,0,'A'),(PTH,1.5,1.0,4,'B')]).Pads())[1:]];bb.Save(pcb);forget(pcb)
print('dbg project drc',[(d['type'],d['severity'],d['items'],d['description'][-40:]) for d in real(pcb,max_items=None,refill_zones=False)['details'] if d['type']=='annular_width'],'\n fab',[(d['type'],d['items'],d['description'][-40:]) for d in F.below_fab_limits(pcb,'jlcpcb')])
case('same ref twice, .15 and .02',lambda b:(thin(b,'Q1',20,.02),thin(b,'Q1',40,.15)),['Q1'])
case('one part: ring .15 and an offset hole with .02',lambda b:[p.SetOffset(_at(.23,0)) for p in list(_pads(b,'Q1',20,20,[(PTH,1.3,1.0,0,'A'),(PTH,1.5,1.0,4,'B')]).Pads())[1:]],['Q1'])
case('offset hole + thin pad: is the advice enough',lambda b:[p.SetOffset(_at(.1,0)) for p in _pads(b,'Q1',20,20,[(PTH,1.3,1.0,0,'A')]).Pads()],['Q1'])
case('pad Q1 to pad Q2',lambda b:(_pads(b,'Q1',20,20,[(SMD,.5,0,0,'A')]),_pads(b,'Q2',20.6,20,[(SMD,.5,0,0,'B')])),['Q1'])
case('pad Q1 to track',lambda b:(_pads(b,'Q1',20,20,[(SMD,.5,0,0,'A')]),_track(b,(15,20.45),(25,20.45),.2,'T')),['Q1'])
case('track net named pad of Q1',lambda b:(_track(b,(15,20),(25,20),.1,'pad of Q1'),_via(b,30,30,.4,.15,'x pad 1 of Q1')),['Q1'])
case('texts in copper',lambda b:[(t:=P.PCB_TEXT(b),t.SetText(s),t.SetLayer(P.F_Cu),t.SetPosition(_at(20,20+4*i)),t.SetTextThickness(iu(.05)),t.SetTextSize(_at(1,1)),b.Add(t),_track(b,(10.5,20+4*i),(30,20+4*i),.2,'T')) for i,s in enumerate(('pad of Q1','pad 1 of Q1 on'))],['Q1',"Q1'"])
case('ref "X of Q1" and "Q1 on Z"',lambda b:(thin(b,'X of Q1',20),_pads(b,'Q1 on Z',30,20,[(SMD,.5,0,0,'A'),(SMD,.5,0,.6,'B')])),['Q1'])
case('refs with space, empty, REF**',lambda b:(thin(b,'J 1',20),thin(b,'',30),thin(b,'REF**',40)),['J','1','J 1','','REF**'])
case('edge',lambda b:_pads(b,'Q1',10.4,20,[(SMD,.5,0,0,'A')]),['Q1'])
case('Q1 in 4L: hole to inner track',lambda b:(thin(b,'Q1',20,.2),_track(b,(15,20.83),(25,20.83),.1,'T',P.In1_Cu)),['Q1'],4)
def zone(b):
    _pads(b,'Q1',20,20,[(SMD,.5,0,0,'A')]);z=P.ZONE(b);z.SetLayer(P.F_Cu);z.SetNet(_net(b,'G'));o=z.Outline();o.NewOutline()
    for x,y in ((15,15),(25,15),(25,25),(15,25)): o.Append(_at(x,y))
    z.SetLocalClearance(iu(.1));b.Add(z);b.GetDesignSettings().m_MinClearance=iu(.05);b.GetDesignSettings().m_NetSettings.GetDefaultNetclass().SetClearance(iu(.1));P.ZONE_FILLER(b).Fill(b.Zones())
case('area round Q1',zone,['Q1'])
case('unknown ref',lambda b:thin(b,'Q1',20),['Q9','q1'])
