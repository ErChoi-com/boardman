import sys,random,tempfile; from pathlib import Path
sys.path[:0]=['/repo','/repo/tests']
import test_sch_power as T; from kicad_mcp import sch_router as R, sch_power as PW
w=Path(tempfile.mkdtemp())
for seed in range(6):
    ys=random.Random(seed).sample([50,54,58],3)
    for rail in ('+5V','GND'):
        sch=T._parts(w,*((f"R{i+1}",60+8*i,y,0 if rail=='+5V' else 180) for i,y in enumerate(ys)))
        o=R.route_schematic; log=[]
        def spy(*a,**k):
            r=o(*a,**k); log.append((a[1],{x:y for x,y in r.items() if x!='segments'})); return r
        R.route_schematic=spy
        out=PW.wire_power(sch,rail,['R1.1','R2.1','R3.1']); R.route_schematic=o
        print(seed,rail,ys,T._symbol_places(sch,rail),'' if len(out['symbols'])==1 else log)
