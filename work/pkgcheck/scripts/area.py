import sys,json,glob; sys.path.insert(0,'/repo/tests/outside'); import check_package as cp
from pathlib import Path
for o,n in (('thnode',2),('One-Air-Max',4),('tinytapeout-demo',4)):
    d=Path('/w/exp/out-'+o); st=json.loads((d/'stats.json').read_text())['board']
    hs=[]
    for f in d.glob('g/*.drl'): hs+=cp.read_drill(f.name,f.read_bytes(),n)[0]
    cut=cp.unary_union([h.shape for h in hs])
    for side,ext in (('front','gtl'),('back','gbl')):
        f=next(d.glob('g/*.'+ext)); s=cp.read_gerber(f.name,f.read_bytes()).shape
        print(o,side,st[side+'_copper_area'],'mine %.3f, less holes %.3f'%(s.area,s.difference(cut).area))
