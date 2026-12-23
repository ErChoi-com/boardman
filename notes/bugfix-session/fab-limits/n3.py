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
case('ref "X of Q1" and "Q1 on Z"',lambda b:(thin(b,'X of Q1',20),_pads(b,'Q1 on Z',30,20,[(SMD,.5,0,0,'A'),(SMD,.5,0,.6,'B')])),['Q1'])
case('refs with space, empty, REF**',lambda b:(thin(b,'J 1',20),thin(b,'',30),thin(b,'REF**',40)),['J','1','J 1','','REF**'])
print('--- advice')
def ad(lib,rot,back,fn=None,L=2):
    global k;k+=1;pcb,b=_bare(W,L,None,f'a{k}');fp=load_footprint(lib,W) if isinstance(lib,str) else lib(b)
    fp.SetReference('Q1');fp.SetPosition(_at(35,30))
    for p in fp.Pads():
        if p.GetNumber(): p.SetNet(_net(b,'N'+p.GetNumber()))
    b.Add(fp)
    if back: fp.Flip(_at(35,30),P.FLIP_DIRECTION_LEFT_RIGHT)
    fp.SetOrientationDegrees(rot);b.Save(pcb);forget(pcb);need=RU.fab_limits(pcb,'jlcpcb')[0]
    b=load(pcb);fp=b.FindFootprintByReference('Q1');before=[(p.GetSizeX(),p.GetSizeY()) for p in fp.Pads()]
    sp=F._limit_spots(b,need,F.below_fab_limits(pcb,'jlcpcb'));t=next((x['text'] for x in sp if x['name']),None);assert before==[(p.GetSizeX(),p.GetSizeY()) for p in fp.Pads()]
    nm=(lib if isinstance(lib,str) else 'own').split(':')[-1][:45]
    if not t: print(nm,rot,back,'NO ADVICE, raw:',[(x['text'][:130],x['parts']) for x in sp][:3],flush=True);return
    sz={(tuple(float(x) for x in m[3].split(' x '))):(float(m[1]),float(m[2])) for m in re.finditer(r'([\d.]+) x ([\d.]+) mm for the ([\d. x]+?) mm hole',t)}
    for p in fp.Pads():
        if p.GetAttribute()!=PTH: continue
        d=tuple(dict.fromkeys((round(p.GetDrillSizeX()/1e6,4),round(p.GetDrillSizeY()/1e6,4))))
        r=min(p.GetSizeX()-p.GetDrillSizeX(),p.GetSizeY()-p.GetDrillSizeY())/2e6
        if d in sz and r<need['part_ring_mm']-.0005:
            p.SetSize(_at(max(sz[d][0],0),max(sz[d][1],0)))
    b.Save(pcb);forget(pcb);left=[x['type'] for x in F.below_fab_limits(pcb,'jlcpcb')]
    Path(pcb).with_suffix('.kicad_dru').write_text('(version 1)\n(rule x (constraint clearance (min 1mm)))\n')
    g=[float(m[1]) for x in real(pcb,max_items=None,refill_zones=False)['details'] if x['type']=='clearance' and (m:=re.search(r'actual ([\d.]+)',x['description']))]
    print(nm,rot,'back' if back else 'front','| left after advice',sorted(set(left)),'| KiCad min gap',min(g) if g else '>1','|',t[-190:],flush=True)
def slot(b):
    fp=_pads(b,'Q1',35,30,[(PTH,(1.1,2.3),(.9,1.9),0,'1'),(PTH,(2.2,1.1),(1.9,.9),2.4,'2'),(SMD,(.6,1.0),0,-1.2,'3')]);b.Remove(fp);return fp
def offs(b):
    fp=_pads(b,'Q1',35,30,[(PTH,1.3,1.0,0,'1')]);next(iter(fp.Pads())).SetOffset(_at(.1,0));b.Remove(fp);return fp
for lib in ('Package_TO_SOT_THT:TO-92_Inline','Connector_PinHeader_1.27mm:PinHeader_2x04_P1.27mm_Vertical',slot):
    for rot,back in ((0,0),(30,0),(90,1),(37,1)): 
        try: ad(lib,rot,back)
        except Exception as e: print('EXC',lib,rot,back,type(e).__name__,e)
ad(offs,0,0)

def usb(b):
    fp=_pads(b,'Q1',35,30,[(PTH,(1.0,2.1),(.7,1.7),0,'1'),(PTH,(1.0,1.8),(.7,1.4),5,'2')]);b.Remove(fp);return fp
def rr(b):
    fp=_pads(b,'Q1',35,30,[(PTH,(1.3,1.8),1.0,0,'1'),(PTH,(1.3,1.8),1.0,2.0,'2')])
    for p,s in zip(fp.Pads(),(P.PAD_SHAPE_ROUNDRECT,P.PAD_SHAPE_RECT)): p.SetShape(s)
    b.Remove(fp);return fp
for f in (usb,rr):
    for r,k_ in ((0,0),(37,1)): ad(f,r,k_)
