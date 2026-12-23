import sys,shutil,time; sys.path.insert(0,'/w'); from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.routing import fill_zones
fz=getattr(fill_zones,'fn',fill_zones)
found=sorted(Path('/usr/share/kicad/demos').rglob('*.kicad_pcb')) if Path('/usr/share/kicad/demos').exists() else []
print(len(found),'demo boards')
for f in found:
    if f.stat().st_size>6e6: continue
    d=Path('/tmp/z')/f.stem; shutil.copytree(f.parent,d,dirs_exist_ok=True); p=str(d/f.name); t=time.time()
    try:
        a=len(F._outdated_zones(p)); fz(p); b=F._outdated_zones(p); print(f.stem,'as shipped',a,'after refill',len(b),b[:2],round(time.time()-t),flush=True)
    except Exception as e: print(f.stem,'CRASH',type(e).__name__,str(e)[:120],flush=True)
