import sys,shutil
sys.path.insert(0,'/a/wt8')
from kicad_mcp.design_check import check_board,_SECTIONS
shutil.copytree('/usr/share/kicad/demos','/tmp/demos',dirs_exist_ok=True); shutil.copytree('/a/wt8/examples/NodeX-F407/NodeX-F407','/tmp/nx',dirs_exist_ok=True)
for s in('/tmp/nx/NodeX-F407','/tmp/demos/jetson-agx-thor-baseboard/jetson-agx-thor-baseboard','/tmp/demos/openair-max/One-Air-Max','/tmp/demos/tiny_tapeout/tinytapeout-demo','/tmp/demos/vme-wren/vme-wren'):
    r=check_board(s+'.kicad_pro',None,skip=[k for k in _SECTIONS if k!='erc'])['sections']['erc']
    m=lambda k:[x for x in r[k] if x.startswith('multiple_net')]
    print(s,r['status'],'multi F',len(m('failures')),'W',len(m('warnings')),'other F',len(r['failures'])-len(m('failures')),(m('failures')+m('warnings'))[:1],flush=True)
