import sys,shutil,glob,os,subprocess
sys.path.insert(0,'/a/wt9')
from pathlib import Path
from kicad_mcp.cli_tools import run_erc
shutil.copytree('/usr/share/kicad/demos','/tmp/demos',dirs_exist_ok=True)
for p in sorted(glob.glob('/tmp/demos/**/*.kicad_pro',recursive=True)):
    s=p[:-3]+'sch'
    if not os.path.exists(s): continue
    try:
        r=run_erc(s,max_items=None); m=[v for v in r['details'] if v['type']=='multiple_net_names']
        print(p[11:],'multi',len(m),'not excluded',sum(not v.get('excluded') for v in m),'errors',sum(v['severity']=='error' for v in r['details']),flush=True)
        for v in m[:12]: print('    ',v.get('excluded',''),v['items'])
    except Exception as e: print(p[11:],'EXC',str(e)[:150],flush=True)
print('END')
