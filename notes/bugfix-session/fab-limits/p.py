import sys,hashlib,tempfile,json;sys.path[:0]=['/w','/w/tests']
from pathlib import Path
import pcbnew,test_fab_limits as T
from test_fab_limits import _bare,_pads,_track,_via,_at,_net,_below,PTH,SMD,F,RU,iu,_call,forget
W=Path(tempfile.mkdtemp());n=0
CONN=pcbnew.PAD_ATTRIB_CONN
def go(name,expect,make,layers=2,cu=None,raw=False):
    global n;n+=1
    pcb,b=_bare(W,layers,cu,f'b{n}')
    try:
        make(b);r=_below(pcb,b)
        ok='ok  ' if bool(r)==expect else 'DIFF'
        print(ok,f'{layers}L {"2oz" if cu else "1oz"}',name,'| expect',('FAULT' if expect else 'clean'),'| got',[(t,i[:110]) for t,i in r][:4],flush=True)
    except Exception as e: print('EXC',name,type(e).__name__,str(e)[:200],flush=True)
    return pcb
def one(size,hole,**k):
    def f(b):
        fp=_pads(b,'J1',30,30,[(PTH,size,hole,0,'A')]);p=next(iter(fp.Pads()))
        for a,v in k.items():
            if a=='off': p.SetOffset(_at(*v))
            if a=='prop': p.SetProperty(v)
            if a=='shape': p.SetShape(v)
            if a=='rot': fp.SetOrientationDegrees(v)
            if a=='number': p.SetNumber(v)
    return f
def tk(gap,layer=pcbnew.F_Cu,size=1.4,hole=1.0,arc=False,off=0):
    def f(b):
        fp=_pads(b,'J1',30,30,[(PTH,size,hole,0,'A')])
        if off: next(iter(fp.Pads())).SetOffset(_at(0,-off))
        h=(hole[1] if isinstance(hole,tuple) else hole)/2
        _track(b,(25,30+h+gap+.1),(35,30+h+gap+.1),.2,'T',layer)
    return f
P=pcbnew
for L,cu,mn in ((2,None,.18),(4,None,.15),(2,.07,.254),(4,.07,.254)):
    bad,good=mn-.02,mn+.01
    go('round bad',True,one(1+2*bad,1.0),L,cu); go('round good',False,one(1+2*good,1.0),L,cu)
    go('rect bad',True,one((1+2*bad,2),1.0,shape=P.PAD_SHAPE_RECT),L,cu)
    go('oval hole rotated 30 bad',True,one((1+2*bad,2.6),(1.0,2.0),rot=30),L,cu)
    go('oval hole rotated 30 good',False,one((1+2*good,2.6),(1.0,2.0),rot=30),L,cu)
    go('hole offset .15, thin side bad',True,one(1+2*mn+.1,1.0,off=(.15,0)),L,cu)
    go('hole offset .15, thin side good',False,one(1+2*mn+.32,1.0,off=(.15,0)),L,cu)
    for nm,pr in (('pressfit',P.PAD_PROP_PRESSFIT),('mechanical',P.PAD_PROP_MECHANICAL),('testpoint',P.PAD_PROP_TESTPOINT),('heatsink-marked 1.0 mm hole',P.PAD_PROP_HEATSINK),('castellated-marked',P.PAD_PROP_CASTELLATED)):
        go(nm+' bad ring',True,one(1+2*bad,1.0,prop=pr),L,cu)
def cust(extra):
    def f(b):
        fp=_pads(b,'J1',30,30,[(PTH,1.2,1.0,0,'A')]);p=next(iter(fp.Pads()))
        p.SetShape(P.PAD_SHAPE_CUSTOM);p.SetAnchorPadShape(P.F_Cu,P.PAD_SHAPE_CIRCLE)
        p.AddPrimitivePoly(P.F_Cu,P.VECTOR_VECTOR2I([_at(-extra,-extra),_at(extra,-extra),_at(extra,extra),_at(-extra,extra)]),0,True)
    return f
go('custom: anchor .1 ring, polygon wide',False,cust(1.0)); go('custom: polygon narrow',True,cust(.55))
def under(num,hole=1.0,size=1.2,front=2.5):
    def f(b):
        fp=_pads(b,'J1',30,30,[(SMD,front,0,0,'A'),(PTH,size,hole,0,'A')])
        for p in fp.Pads(): p.SetNumber(num)
    return f
go('1.0 mm lead hole, ring .1, inside SMD pad of same number',True,under('1')); 
go('thermal vias .35/.45 in SMD pad',False,under('9',.35,.45))
def stack(b):
    fp=_pads(b,'J1',30,30,[(PTH,1.6,1.0,0,'A')]);p=next(iter(fp.Pads()))
    ps=p.Padstack();ps.SetMode(P.PADSTACK.MODE_FRONT_INNER_BACK);p.SetSize(P.F_Cu,_at(1.6,1.6));p.SetSize(P.B_Cu,_at(1.2,1.2));p.SetSize(P.In1_Cu,_at(1.6,1.6))
go('padstack: back ring .1',True,stack,2);go('padstack: back ring .1',True,stack,4)
def castel(edge):
    def f(b):
        fp=_pads(b,'J1',10,30,[(PTH,1.0,.6,0,'A')]);p=next(iter(fp.Pads()));p.SetProperty(P.PAD_PROP_CASTELLATED);
    return f
go('castellated good on the edge',False,castel(0));go('castellated good on the edge',False,castel(0),4)
for L in (2,4):
    go('track .26 outer',True,tk(.26,size=1.3 if L==4 else 1.36,off=.05 if L==2 else 0),L)
    go('arc-free slot .26',True,tk(.26,size=(1.3,2.3),hole=(1.0,2.0)),4)
    go('track .29',False,tk(.29,size=1.3 if L==4 else 1.36),L)
def arc(b):
    _pads(b,'J1',30,30,[(PTH,1.3,1.0,0,'A')]);a=P.PCB_ARC(b);r=.5+.26+.1
    a.SetStart(_at(30-r,30));a.SetMid(_at(30,30+r));a.SetEnd(_at(30+r,30));a.SetWidth(iu(.2));a.SetNet(_net(b,'T'));a.SetLayer(P.F_Cu);b.Add(a)
go('arc track .26',True,arc,4)
go('back track .26 (4L)',True,tk(.26,P.B_Cu,1.3),4);go('inner 2oz .29',True,tk(.29,P.In1_Cu,1.6),4,.07)
def two(at1,at2,g,n1='A',n2='B',L=None):
    def f(b): _pads(b,'R1',30,30,[(at1,.5,0 if at1!=PTH else .1,0,n1),(at2,.5,0,.5+g,n2)])
    return f
for L in (2,4):
    go('SMD/SMD .13',True,two(SMD,SMD,.13),L);go('edge-connector pads .13',True,two(CONN,CONN,.13),L);go('edge/SMD .13',True,two(CONN,SMD,.13),L);go('SMD/SMD .15',False,two(SMD,SMD,.15),L);go('SMD/SMD no net .13',True,two(SMD,SMD,.13,'A',''),L)
def ptps(g):
    return lambda b:_pads(b,'J1',30,30,[(PTH,1.4,1.0,0,'A'),(PTH,1.4,1.0,1.4+g,'B')])
go('PTH/PTH pads .13',True,ptps(.13),2);go('PTH/PTH pads .10',True,ptps(.10),4)
go('PTH/SMD pads .13',True,lambda b:_pads(b,'J1',30,30,[(PTH,1.4,1.0,0,'A'),(SMD,1.4,0,1.53,'B')]),2)
def twoparts(b):
    _pads(b,'R1',30,30,[(SMD,.5,0,0,'A')]);_pads(b,'R2',30.63,30,[(SMD,.5,0,0,'B')])
go('SMD pads of two parts .13',True,twoparts)
# zones with own clearance
def zone(clr):
    def f(b):
        _track(b,(20,30),(40,30),.2,'T');z=P.ZONE(b);z.SetLayer(P.F_Cu);z.SetNet(_net(b,'G'));o=z.Outline();o.NewOutline()
        for x,y in ((15,20),(45,20),(45,40),(15,40)): o.Append(_at(x,y))
        z.SetLocalClearance(iu(.2));b.Add(z);P.ZONE_FILLER(b).Fill(b.Zones());z.SetLocalClearance(iu(clr))
    return f
go('zone filled at .2, asks .2',False,zone(.2));go('zone filled at .2, now asks .5',False,zone(.5))
def drills(L):
    return lambda b:_via(b,30,30,.45,.15 if L==2 else .15,'A')
go('via .15 hole',True,drills(2));go('4L via .15/.25 costs extra (point 1: .2 is the free minimum)',True,lambda b:_via(b,30,30,.25,.15,'A'),4)
go('part hole gap .3 4L',True,lambda b:_pads(b,'J1',30,30,[(PTH,1.3,1,0,'A'),(PTH,1.3,1,1.3,'A')]),4)
# project tricks + file hashes
pcb,b=_bare(W,2,None,'proj');_pads(b,'J1',30,30,[(PTH,1.2,1.0,0,'A')]);_pads(b,'R1',50,30,[(SMD,.5,0,0,'A'),(SMD,.5,0,.63,'B')]);b.Save(pcb);forget(pcb)
pro=Path(pcb).with_suffix('.kicad_pro');d=json.loads(pro.read_text());d['board']['design_settings']['rule_severities']={**d['board']['design_settings'].get('rule_severities',{}),'annular_width':'ignore','clearance':'ignore'};pro.write_text(json.dumps(d))
Path(pcb).with_suffix('.kicad_dru').write_text('(version 1)\n(rule x (constraint annular_width (min 0.01mm)))\n(rule y (constraint clearance (min 0.01mm)))\n')
h=lambda:{str(f.relative_to(Path(pcb).parent)):hashlib.md5(f.read_bytes()).hexdigest() for f in Path(pcb).parent.rglob('*') if f.is_file()}
a=h();r=F.below_fab_limits(pcb,'jlcpcb');z=h();print('ignored+rules:',[x['type'] for x in r],[x['description'] for x in r]);print('files changed by below_fab_limits:',{k for k in a|z if a.get(k)!=z.get(k)})
res=_call(F.fab_package,pcb,waive=[c for c in F.CHECKS if c!='fab_limits']);z2=h();print(res.get('blocked_by'));print('by fab_package:',{k for k in a|z2 if a.get(k)!=z2.get(k)})
pcb,b=_bare(W,2,.105,'p3');b.Save(pcb);forget(pcb);print('preset 3 oz',_call(RU.set_design_rules,pcb,preset='jlcpcb'))
pcb,b=_bare(W,4,None,'p4');b.Save(pcb);forget(pcb);print('mixed',RU.fab_limits(pcb,'jlcpcb')[1])
