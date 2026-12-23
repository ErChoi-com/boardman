import sys,shutil,time,json; sys.path[:0]=['/repo','/repo/tests']
from pathlib import Path
W=Path('/w/good')
which=sys.argv[1]
from kicad_mcp.fab import fab_package
t=time.time()
if which=='sensenode':
    import test_board_e2e as e
    e._routed(); print('routed',time.time()-t,flush=True)
    r=e._package(e._project()['pcb'])
    shutil.copytree(e._project()['dir'],W/which,dirs_exist_ok=True)
else:
    src=Path(sys.argv[2]); shutil.copytree(src,W/which,dirs_exist_ok=True)
    r=fab_package(str(next((W/which).glob('*.kicad_pcb'))),waive=sys.argv[3:] or None)
print(json.dumps({k:v for k,v in r.items() if k not in('gerber_files',)},default=str)[:3000]); print(time.time()-t)
