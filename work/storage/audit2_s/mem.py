from com import *
import gc
mode,demo=sys.argv[1:3]
src=next(Path('/usr/share/kicad/demos').rglob(demo+'.kicad_pcb')); d=Path(tempfile.mkdtemp())/'p'; shutil.copytree(src.parent,d); b=str(d/src.name)
if mode=='nodrop': storage._ON_ROLLBACK[:]=[lambda bs:[app.forget(x) for x in bs]]
def rss(): return int(next(l for l in open('/proc/self/status') if l.startswith('VmRSS')).split()[1])//1024
print(mode,demo,os.path.getsize(b)//1024,'kB pcb',os.path.getsize(b[:-3]+'pro')//1024,'kB pro'); app.load(b); t=time.time(); out=[rss()]
for i in range(1,201):
    try: batch.pcb_apply(b,[{"op":"net_class","name":"New","track_width_mm":0.7},{"op":"text","text":"zz","x_mm":5,"y_mm":5},{"op":"move","ref":"NOPE","x_mm":1,"y_mm":1}])
    except RuntimeError: pass
    if i%25==0: gc.collect(); out.append(rss())
    if time.time()-t>230: print('stop at',i); break
print('RSS MB',out,'s/rollback',round((time.time()-t)/i,2)); print('list /tmp',sorted(p.name for p in Path('/tmp').iterdir()))
