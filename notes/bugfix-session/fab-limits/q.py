src=open('/s/aud_fab/lim/p.py').read().split('P=pcbnew\n')[0]+'P=pcbnew\n';exec(src)
def hh(gap,sep,nets=('A','B'),h=(1.0,1.0),size=1.3,ox=0):
    def f(b):
        w=(h[0][0] if isinstance(h[0],tuple) else h[0]);
        if sep:
            _pads(b,'J1',30,30,[(PTH,size,h[0],0,nets[0])]);_pads(b,'J2',30+w+gap,30,[(PTH,size,h[1],0,nets[1])])
        else:_pads(b,'J1',30,30,[(PTH,size,h[0],0,nets[0]),(PTH,size,h[1],w+gap,nets[1])])
    return f
for L in (2,4):
    for g in (.42,.46,.52):
        go(f'holes {g} one part two nets',g<(.5 if L==2 else .45),hh(g,0),L);go(f'holes {g} two parts one net',g<(.5 if L==2 else .45),hh(g,1,('A','A')),L)
    go('slots .42 apart',True,hh(.42,0,('A','B'),((1.0,2.0),(1.0,2.0)),(1.3,2.3)),L)
def stack(f,i,k,L,cu=P.In1_Cu):
    def g(b):
        fp=_pads(b,'J1',30,30,[(PTH,1.6,1.0,0,'A')]);p=next(iter(fp.Pads()))
        p.Padstack().SetMode(P.PADSTACK.MODE_FRONT_INNER_BACK)
        for lay,s in ((P.F_Cu,f),(P.In1_Cu,i),(P.B_Cu,k)): p.SetSize(lay,_at(s,s))
        print('   sizes',[p.GetSize(x).x/1e6 for x in (P.F_Cu,P.In1_Cu,P.B_Cu)])
    return g
for L in (2,4):
    go('padstack front .1',True,stack(1.2,1.6,1.6,L),L);go('padstack back .1',True,stack(1.6,1.6,1.2,L),L);go('padstack back .02',True,stack(1.6,1.6,1.04,L),L)
go('padstack inner .1',True,stack(1.6,1.2,1.6,4),4)
go('track .26 beside hole marked heatsink, hole 1.0',True,lambda b:(next(iter(_pads(b,'J1',30,30,[(PTH,1.3,1.0,0,'A')]).Pads())).SetProperty(P.PAD_PROP_HEATSINK),_track(b,(25,30.86),(35,30.86),.2,'T')),4)
go('zone .26 from part hole, 4L outer (page: PTH to track)',False,lambda b:None,4)
import collections
R=collections.defaultdict(list);C=[]
for lib in sorted(Path('/usr/share/kicad/footprints').glob('*.pretty')):
    for f in sorted(lib.glob('*.kicad_mod')):
        try: fp=P.FootprintLoad(str(lib),f.stem)
        except Exception: continue
        pads=list(fp.Pads());S=[p for p in pads if p.GetAttribute()==P.PAD_ATTRIB_SMD]
        if any(p.GetAttribute()==CONN for p in pads): C.append(f.stem)
        for p in pads:
            if p.GetAttribute()!=PTH: continue
            h=min(p.GetDrillSizeX(),p.GetDrillSizeY())/1e6;r=min(p.GetSizeX()-p.GetDrillSizeX(),p.GetSizeY()-p.GetDrillSizeY())/2e6
            if h<=.3: continue
            if p.GetProperty()==P.PAD_PROP_HEATSINK: R['marked'].append((round(h,2),round(r,3),lib.stem+':'+f.stem))
            elif any(q.GetNumber()==p.GetNumber() and q.HitTest(p.GetPosition()) for q in S): R['in smd'].append((round(h,2),round(r,3),lib.stem+':'+f.stem))
for k,v in R.items():
    print(k,'pads',len(v),'footprints',len({x[2] for x in v}),'by hole',sorted(collections.Counter(x[0] for x in v).items()))
    big={(x[0],x[1],x[2]) for x in v if x[0]>=.5}; print('  hole>=.5:',len({x[2] for x in big}),'ring<.18 among them',len({x[2] for x in big if x[1]<.1795}),sorted(big,key=lambda x:x[1])[:14])
print('footprints with edge-connector pads',len(C),C[:6])
