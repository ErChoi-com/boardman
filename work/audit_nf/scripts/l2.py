import sys,shutil,tempfile; ROOT=sys.argv[1]
from pathlib import Path
sys.path[:0]=[ROOT]
from kicad_mcp import layout_checks as L
import pcbnew
W=Path(tempfile.mkdtemp()); shutil.copytree('/a/wt6/examples',W/'ex')
for p in sorted((W/'ex').rglob('*.kicad_pcb')):
    b=pcbnew.LoadBoard(str(p)); nets=[str(n) for n in b.GetNetsByName()]
    u=[n for n in nets if any(x in n.upper() for x in('USB','CAN','D+','D-','DP','DM'))][:14]
    print('##',p.name,u)
    for t in ({n:90 for n in u},{'*SCK*':50,'*SCL*':50,'*SWCLK*':50}):
        try:
            r=L.check_impedance(str(p),t,10); print(r['status'],len(r['findings'])); [print('  ',f['net'],f['layer'],f['kind'],f['width_mm'],f['gap_mm'],f.get('pour_gap_mm'),f['length_mm'],f['z_ohm'],f['ok']) for f in r['findings'][:40]]; [print('  NC',str(q)[:260]) for q in r['not_checked'][:12]]
        except Exception as e: print('EXC',type(e).__name__,str(e)[:200])
