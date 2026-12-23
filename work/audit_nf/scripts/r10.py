import sys,json,shutil,tempfile
from pathlib import Path
sys.path[:0]=['/a/wt5','/a/wt5/tests']
from kicad_mcp.design_check import check_design,worst_case
W=Path(tempfile.mkdtemp()); shutil.copytree('/a/wt5/examples',W/'ex')
for p in sorted((W/'ex').rglob('*.kicad_pro')):
    s=p.with_suffix('.kicad_sch')
    if not s.exists(): continue
    f=p.parent/'intent.json'; it=json.loads(f.read_text()) if f.exists() else None
    for fn in(check_design,worst_case):
        r=fn(str(s),it); print('##',p.stem,fn.__name__,r['status'])
        for q in r.get('findings',[]):
            if not q['ok']: print('  BAD',q['check'],q['part'],q['formula'][:120])
        for q in r.get('needs',[]): print('  need',q['check'],q['part'],q['why'][:200])
        if fn is worst_case: print('  ',(r.get('why') or '')[:600])
