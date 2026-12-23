import time,sys,tempfile,shutil
from pathlib import Path
from kicad_mcp import stress, check_voltages as CV
real=CV._check_voltages; t=[]
def timed(*a,**k):
    s=time.time()
    try: return real(*a,**k)
    finally: t.append(time.time()-s)
CV._check_voltages=timed
for src in ("examples/gamepad-two-stick/board/gamepad.kicad_sch","examples/NodeX-F407/NodeX-F407/NodeX-F407.kicad_sch"):
    d=Path(tempfile.mkdtemp())/"p"; shutil.copytree(Path(src).parent,d)
    for _ in range(3):
        t.clear(); s=time.time(); r=stress.check_stress(str(d/Path(src).name)); 
        print(Path(src).stem, "total %.2f s"%(time.time()-s), ["%.2f"%x for x in t], r["passed"], r.get("dc_currents",{}).get("overall"))
