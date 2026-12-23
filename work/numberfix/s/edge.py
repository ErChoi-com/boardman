import sys,glob; sys.path.insert(0,sys.argv[1])
from kicad_mcp.edge_check import check_edge_connectors as C
import kicad_mcp.edge_check as X
assert X.__file__.startswith(sys.argv[1])
import shutil; shutil.copytree('/usr/share/kicad/demos','/tmp/demos',dirs_exist_ok=True); shutil.copytree('/repo/examples','/tmp/ex',dirs_exist_ok=True)
for f in sorted(glob.glob('/tmp/demos/**/*.kicad_pcb',recursive=True)+glob.glob('/tmp/ex/**/*.kicad_pcb',recursive=True)):
    try: r=C(f)
    except Exception as e: print(f,'EXC',e); continue
    if not r['connectors']: print(f[5:],r['passed'],'none'); continue
    print(f[5:],r['passed'],'fails',len(r['failures']),'gaps',r.get('not_checked')); 
    for e in r['connectors']:
        if 'note' in e: print('     ',e['ref'],e['footprint'],e['note'])
