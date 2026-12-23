import sys; sys.path.insert(0,".")
import glob,time
from kicad_mcp.layout_checks import check_impedance
from kicad_mcp.explore_pcb import Board
for p,t in (("examples/NodeX-F407/NodeX-F407/NodeX-F407.kicad_pcb",0),("examples/gamepad-two-stick/board/gamepad.kicad_pcb",0)):
    nets={n for n,*_ in Board(p).segs}; tg={n:90 for n in nets if "USB" in n or n.strip('/') in('DP','DM')} ; t0=time.time(); pr=__import__("cProfile").Profile(); r=pr.runcall(check_impedance,p,tg,10); __import__("pstats").Stats(pr).sort_stats("cumtime").print_stats(14)
    print(p,sorted(tg),r['status'],round(time.time()-t0,1),'s',r.get('why','')[:300])
    for f in r['findings']: print('  ',f['net'],f['layer'],f['width_mm'],f['gap_mm'],f.get('pour_gap_mm'),f['length_mm'],f['z_ohm'],f['ok'])
