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
for i in range(n): parts.add(re.search(r'DEVICE "DEV_Resistor_SMD:R_0805_2012Metric"\nPART "(.*)"',gen_text().replace('\r',''))[1])
print('gencad: PART seen for the 0805 device',parts,flush=True)
for k in T._DET:
    first=None;res={}
    for i in range(n):
        try: c=g['content']([k])
        except Exception as e: res['ERR '+str(e)[:200]]=res.get('ERR',0)+1;continue
        if first is None:first=c
        q=T._first_difference(first,c);res[q]=res.get(q,0)+1
    print(k,{str(a)[:900]:v for a,v in res.items()},flush=True)
