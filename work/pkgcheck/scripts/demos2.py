import sys,time,subprocess; sys.path[:0]=['/repo/tests/outside']
from pathlib import Path
import check_package as cp
D=Path('/usr/share/kicad/demos'); W=Path('/tmp/dd'); W.mkdir()
def sh(*a):
    q=subprocess.run(['kicad-cli',*map(str,a)],capture_output=True,text=True)
    if q.returncode: raise RuntimeError(q.stderr[-200:]+q.stdout[-200:])
def pkg(pcb,out):
    g=out/'gerbers'; g.mkdir(parents=True); lay=cp.Board(pcb).copper
    sh('pcb','export','gerbers','--check-zones','-l',','.join(lay+['F.Mask','B.Mask','F.Paste','B.Paste','F.SilkS','B.SilkS','Edge.Cuts']),'-o',f'{g}/',pcb)
    sh('pcb','export','drill','--excellon-separate-th','-o',f'{g}/',pcb)
    for s in ('front','back'): sh('pcb','export','pos','--format','csv','--units','mm','--exclude-dnp','--side',s,'-o',out/f'{s}-pos.csv',pcb)
    s=pcb.with_suffix('.kicad_sch')
    if s.is_file(): sh('sch','export','bom','--exclude-dnp','--fields','Reference,Value,Footprint,LCSC,QUANTITY','--labels','Refs,Value,Footprint,LCSC,Qty','--group-by','Value,Footprint','-o',out/'bom.csv',s)
bs=[b for b in sorted(D.rglob('*.kicad_pcb'),key=lambda p:p.stat().st_size)]
lo,hi=map(float,sys.argv[1:3])
for n,b in enumerate(bs):
    if not lo<=b.stat().st_size/1e6<hi: continue
    t=time.time(); o=W/str(n)
    try: pkg(b,o); r=cp.check(o,b,cli='kicad-cli',bottom_turns='kicad')
    except Exception as e: print('##',b.relative_to(D),'could not:',str(e)[:300]); continue
    print('##',b.relative_to(D),f'{time.time()-t:.0f}s',r['verdict'])
    for c in r['checks']:
        if c['status']!='passed':
            print('  ',c['id'],c['status'])
            for p in (c['problems']+c['not_checked'])[:9]: print('      -',p[:260])
