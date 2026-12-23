import sys; sys.path.insert(0, sys.argv[1])
import tempfile, pathlib, glob, shutil, time, json
from kicad_mcp import check_voltages as CV, design_check as D
assert CV.__file__.startswith(sys.argv[1])
shutil.copytree('/usr/share/kicad/demos','/tmp/demos',dirs_exist_ok=True)
pros=[p for p in sorted(glob.glob('/tmp/demos/**/*.kicad_pro',recursive=True))+sorted(glob.glob('/repo/examples/**/*.kicad_pro',recursive=True)) if pathlib.Path(p).with_suffix('.kicad_sch').exists()]
for p in pros:
    s=str(pathlib.Path(p).with_suffix('.kicad_sch')); n=pathlib.Path(p).stem
    try:
        r=D.check_design(s,{}); print(n,'design',r['status'],sorted({(f['check'],f['part'],f['ok']) for f in r['findings']}),sorted({(x['check'],x['part']) for x in r['needs']}),flush=True)
    except Exception as e: print(n,'design EXC',type(e).__name__,str(e)[:150],flush=True)
    try:
        r=CV.check_voltages(s); print(n,'volts',r['status'],[ (v['check'],v.get('pin') or v.get('net') or v.get('part')) for v in r['violations']],len(r['warnings']),flush=True)
    except Exception as e: print(n,'volts EXC',type(e).__name__,str(e)[:150],flush=True)
