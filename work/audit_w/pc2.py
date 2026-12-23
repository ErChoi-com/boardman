exec(open('/w/pc.py').read())
import time
G=Path('/good/gamepad'); P=G/'fab/jlcpcb'
ref=cp.Reference(G,'kicad-cli'); T=cp.check(P,ref)['turns']; parts,_=ref.schematic
d=case(P); f,r,c=rows(d,'bom'); i=c['part']; new=[]
for k,row in enumerate(r):
    m='MPN' if k==0 else parts[re.split('[, ]+',row[c['ref']])[0]].fields.get('MPN','')
    new.append(row[:i]+[m]+[row[i] if k!=1 else 'C9999999']+row[i+1:])
wr(f,new); rep('A2: MPN column right, LCSC of C1 wrong',cp.check(d,ref,turns=T)); 
def sh(*a):
    q=subprocess.run(['kicad-cli',*map(str,a)],capture_output=True,text=True)
    if q.returncode: raise RuntimeError(q.stderr[-200:]+q.stdout[-200:])
def pkg(pcb,out,split=False):
    (out/'gerbers').mkdir(parents=True); g=out/'gerbers'
    lay=[n for n in cp.Board(pcb).copper]
    sh('pcb','export','gerbers','--check-zones','-l',','.join(lay+['F.Mask','B.Mask','F.Paste','B.Paste','F.SilkS','B.SilkS','Edge.Cuts']),'-o',f'{g}/',pcb)
    sh('pcb','export','drill','--excellon-separate-th','-o',f'{g}/',pcb)
    for s in (['front','back'] if split else ['both']): sh('pcb','export','pos','--format','csv','--units','mm','--exclude-dnp','--side',s,'-o',out/f'{s}-pos.csv',pcb)
    s=pcb.with_suffix('.kicad_sch')
    if s.is_file(): sh('sch','export','bom','--exclude-dnp','--fields','Reference,Value,Footprint,LCSC,QUANTITY','--labels','Refs,Value,Footprint,LCSC,Qty','--group-by','Value,Footprint','-o',out/'bom.csv',s)
D=Path('/usr/share/kicad/demos')
pkg(D/'video/video.kicad_pcb',W/'vs',split=True); rep('video, top and bottom position files apart',cp.check(W/'vs',D/'video',cli='kicad-cli'))
for b in sorted(D.rglob('*.kicad_pcb'),key=lambda p:p.stat().st_size):
    if b.stat().st_size>6e6: print('skipped, big',b.relative_to(D)); continue
    t=time.time(); o=W/('d_'+b.stem)
    try: pkg(b,o); r=cp.check(o,b,cli='kicad-cli')
    except Exception as e: print('##',b.relative_to(D),'could not:',str(e)[:300]); continue
    rep(f'{b.relative_to(D)} {time.time()-t:.0f}s',r)
