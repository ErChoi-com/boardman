import sys,shutil,collections,time,re; sys.path.insert(0,'/w'); from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.app import load
try: from kicad_mcp.rules import fab_limits
except ImportError: fab_limits=lambda p,f:(1,'old')
fs=[*Path('/w/examples').rglob('*.kicad_pcb'),*Path('/w/tests/testdata').rglob('*.kicad_pcb'),*sorted(Path('/usr/share/kicad/demos').rglob('*.kicad_pcb'))]
for f in fs:
    if f.stat().st_size>2.5e7: print('BIG',f); continue
    d=Path('/tmp/z')/f.stem; shutil.copytree(f.parent,d,dirs_exist_ok=True); p=str(d/f.name); t=time.time()
    try:
        lim,what=fab_limits(p,'jlcpcb'); r=F.below_fab_limits(p,'jlcpcb'); c=collections.Counter(x['type'] for x in r)
        print('##',f.stem,'|',what,'|',dict(c) if lim else 'NOT CHECKED',round(time.time()-t),flush=True)
        if len(sys.argv)>1:
            g=collections.defaultdict(list)
            for x in r: g[(x['type'],re.sub(r'.*?\((.*)\)',r'\1',x['description']))].append(' / '.join(x['items']))
            for k,v in sorted(g.items(),key=lambda q:-len(q[1]))[:9]: print('    ',len(v),*k,'|',v[0][:150])
            if lim: print('    notes:',[n[:170] for n in F._near_fab_limits(load(p),'jlcpcb',lim)])
    except Exception as e: print('##',f.stem,'CRASH',type(e).__name__,str(e)[:160],flush=True)
