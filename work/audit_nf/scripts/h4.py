import sys; sys.path.insert(0,'/a/wt8')
from collections import Counter
from kicad_mcp.cli_tools import run_erc
for s in('/tmp/nx/NodeX-F407','/tmp/demos/jetson-agx-thor-baseboard/jetson-agx-thor-baseboard','/tmp/demos/openair-max/One-Air-Max','/tmp/demos/vme-wren/vme-wren'):
    a=run_erc(s+'.kicad_sch',max_items=None)['details']; b=run_erc(s+'.kicad_sch',max_items=500)['details']
    e=lambda d:[v['type'] for v in d if v['severity']=='error']; m=lambda d:sum(v['type']=='multiple_net_names' for v in d)
    print(s.split('/')[-1],'total',len(a),'errors all/500',len(e(a)),len(e(b)),'multi all/500',m(a),m(b),'types',Counter(e(a)[:]).most_common(4),Counter(v['type'] for v in a).most_common(3))
    if 'jetson' in s: print([v for v in a if v['severity']=='error'][:5])
