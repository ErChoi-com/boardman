# every format of _DET, exported in turn with a malloc that hands out addresses in random order
import sys,os,re,time,json,zipfile,subprocess;sys.path[:0]=['/w','/w/tests']
from pathlib import Path
import importlib.util
import test_exports as T
from kicad_mcp import exports
import tempfile
n=int(sys.argv[1]);W=Path(tempfile.mkdtemp());d=T._design(W)
import kicad_mcp.app as A
sh=W/'cli.sh';real=str(A.KICAD_CLI);sh.write_text(f'#!/bin/sh\nLD_PRELOAD=/s/aud_fab/shuf.so exec {real} "$@"\n');sh.chmod(0o755)
import kicad_mcp
hit=0
for m in list(sys.modules.values()):
    if getattr(m,'__name__','').startswith('kicad_mcp') and hasattr(m,'KICAD_CLI'): m.KICAD_CLI=sh if isinstance(m.KICAD_CLI,Path) else str(sh);hit+=1
print('patched',hit,flush=True)
src=open('/w/tests/test_exports.py').read()
body=re.search(r'    def content\(case\):\n(.*?)\n        return out',src,re.S)[0]
import textwrap
g=dict(vars(T));g['d']=d;exec(textwrap.dedent(body)+'\n',g)
gen_text=lambda:Path(exports.export_fabrication(d["board"],"gencad")["file"]).read_bytes().decode('latin-1')
parts=set()
for i in range(0): parts.add(re.search(r'DEVICE "DEV_Resistor_SMD:R_0805_2012Metric"\nPART "(.*)"',gen_text().replace('\r',''))[1])
print('gencad: PART seen for the 0805 device',parts,flush=True)

import collections
for k in [('fab','ipc2581'),('fab','odb')]:
    raw=set();sl=set()
    for i in range(n):
        c=g['content']([k])[0]
        t=c if isinstance(c,str) else '\n'.join(a+'\n'+b for a,b in c)
        raw.add(t);sl.add('\n'.join(sorted(t.splitlines())))
    print(k,'distinct as compared',len(raw),'distinct with lines sorted',len(sl),'repr lengths',sorted({len(repr(x)) for x in raw}),flush=True)
    if len(sl)>1:
        a,b=list(sl)[:2];A,B=(collections.Counter(x.splitlines()) for x in (a,b));print(list((A-B))[:4],list((B-A))[:4])
