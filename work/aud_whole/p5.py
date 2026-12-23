import sys, json, shutil
from pathlib import Path
sys.path[:0]=['/repo','/w']
from kicad_mcp import stress as ST, check_voltages as CV
v=sys.argv[1]; d=Path('/tmp/p5'); shutil.rmtree(d,ignore_errors=True); shutil.copytree('/repo/examples/gamepad-two-stick/board',d)
r=ST.check_stress(str(d/'gamepad.kicad_sch'))
print(r.get('status',r['passed'])); print(json.dumps({k:r.get(k) for k in('budgets','dc_currents','not_checked','needs')},indent=0,default=str)[:7000])
print([(f['check'],f['part'],f['value'],f['limit'],f['ok']) for f in r['findings']])
