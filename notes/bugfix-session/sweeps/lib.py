import sys,collections; import pcbnew
from pathlib import Path
from multiprocessing import Pool
def one(lib):
    out=[]
    for f in sorted(Path(lib).glob('*.kicad_mod')):
        try: fp=pcbnew.FootprintLoad(lib,f.stem)
        except Exception: continue
        P=list(fp.Pads()); ring=hole=None
        for p in P:
            if p.GetAttribute()==0 and p.GetProperty()!=pcbnew.PAD_PROP_HEATSINK:
                cov=any(q.GetAttribute()==1 and q.GetNumber()==p.GetNumber() and q.HitTest(p.GetPosition()) for q in P)
                if cov: continue
                r=min(p.GetSizeX()-p.GetDrillSizeX(),p.GetSizeY()-p.GetDrillSizeY())/2e6; h=min(p.GetDrillSizeX(),p.GetDrillSizeY())/1e6
                ring=r if ring is None else min(ring,r); hole=h if hole is None else min(hole,h)
        gap=None
        S=[p for p in P if p.GetAttribute()==1 and p.IsOnLayer(pcbnew.F_Cu) and p.GetNumber()]
        if len(S)<400:
            bb=[(p,p.GetBoundingBox(),p.GetEffectiveShape(pcbnew.F_Cu)) for p in S]
            for i,(p,a,sa) in enumerate(bb):
                for q,b,sb in bb[i+1:]:
                    if p.GetNumber()==q.GetNumber(): continue
                    if a.GetLeft()-150000>b.GetRight() or b.GetLeft()-150000>a.GetRight() or a.GetTop()-150000>b.GetBottom() or b.GetTop()-150000>a.GetBottom(): continue
                    for g in (0.001,0.09,0.0995,0.1195,0.1395,0.1495):
                        if sa.Collide(sb,int(g*1e6)): gap=g if gap is None else min(gap,g); break
        out.append((Path(lib).stem,f.stem,ring,hole,gap))
    return out
libs=sorted(map(str,Path('/usr/share/kicad/footprints').glob('*.pretty')))
with Pool(4) as p: R=[x for r in p.imap_unordered(one,libs) for x in r]
print(len(R),'footprints')
th=[x for x in R if x[2] is not None]; print('with part holes',len(th),'ring<0.18',sum(x[2]<.1795 for x in th),'<0.15',sum(x[2]<.1495 for x in th),'<0.25',sum(x[2]<.2495 for x in th))
c=collections.Counter(x[0] for x in th if x[2]<.1795); print(c.most_common(25))
for x in [x for x in th if x[2]<.1495][:25]: print('  ',x)
print('holes',sorted(collections.Counter(x[3] for x in th if x[3]<0.6).items()))
for x in [x for x in th if x[3]<0.45][:12]: print('  ',x)
g=collections.Counter(x[4] for x in R); print('gap under',g)
c=collections.Counter((x[0],x[4]) for x in R if x[4] and x[4]>0.001); print(c.most_common(40))
