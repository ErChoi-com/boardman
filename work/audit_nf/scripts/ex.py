import sys,shutil,tempfile
from pathlib import Path
sys.path[:0]=['/a/wt','/a/wt/tests']
from kicad_mcp.design_check import check_design
from kicad_mcp.check_voltages import check_voltages
W=Path(tempfile.mkdtemp()); shutil.copytree('/a/wt/examples',W/'ex')
for p in sorted((W/'ex').rglob('*.kicad_pro')):
    s=p.with_suffix('.kicad_sch')
    if not s.exists(): continue
    try:
        r=check_design(str(s)); print('##',p.relative_to(W),r['passed'],r['status'])
        for f in r['findings']:
            if not f['ok'] or f['check'].startswith(('usb','i2c')): print('  ','ok ' if f['ok'] else 'BAD',f['check'],f['part'],f['formula'][:120])
        for n in r['needs']:
            if n['check'].startswith(('usb','i2c')): print('   need',n['check'],n['part'],n['why'][:150])
    except Exception as e: print('##',p,type(e).__name__,e)
    try:
        v=check_voltages(str(s)); print('   voltages',v['passed'],v['status'],v['violations'],'unknown',len(v['unknown']))
    except Exception as e: print('   volt',type(e).__name__,e)
