import sys,csv,shutil,math,re,json;sys.path[:0]=['/w','/s/aud_fab']
import kicad_mcp;from pathlib import Path;import sx
from kicad_mcp import fab as F
fp_=getattr(F.fab_package,'fn',F.fab_package)
for src in('/w/examples/NodeX-F407/NodeX-F407/NodeX-F407.kicad_pcb','/w/examples/gamepad-two-stick/board/gamepad.kicad_pcb'):
    d=Path('/tmp/ex')/Path(src).stem;shutil.copytree(Path(src).parent,d);pcb=str(d/Path(src).name)
    r=fp_(pcb)
    print('=====',Path(src).stem,'ok',r['ok']);
    if not r['ok']:
        for x in r['blocked_by']:print('  BLOCK',x['code'],x['why'][:400])
        r=fp_(pcb,waive=['all'])
    print('checks',{k:v.get('passed') for k,v in r['checks'].items()})
    t=sx.fps(pcb);cpl={x['Designator']:x for x in csv.DictReader(open(r['cpl']))}
    bom=[x for l in csv.DictReader(open(r['bom'])) for x in l['Designator'].split(',')]
    left={a:x['why'] for x in r['left_out'] for a in x['refs']}
    print('fps',len(t),'bom',len(bom),'cpl',len(cpl),'left',len(left),'missing from all',set(t)-set(cpl)-set(left),'overlap',set(cpl)&set(left),'bom-cpl',set(bom)-set(cpl),'cpl-bom',set(cpl)-set(bom))
    for x in r['left_out']:print('  LEFT',x)
    print('  attrs of left',{a:(t[a]['attr'],t[a]['lib']) for a in left if 'copper' not in left[a]or 'JP' in a})
    e={a:math.dist(sx.middle(t[a]),(float(c['Mid X']),float(c['Mid Y']))) for a,c in cpl.items()}
    print('max err',max(e.items(),key=lambda k:k[1]))
    print('exclude_from_pos marked',[a for a in t if 'exclude_from_pos_files' in t[a]['attr']], 'dnp',[a for a in t if 'dnp' in t[a]['attr']])
    print('notes',*r['notes'],sep='\n   ')
    print(open(Path(r['dir'])/'PLACEMENT.txt').read()[:3500])
    print(sorted(p.name for p in Path(r['dir']).iterdir()))
