from r6 import *
import shutil
shutil.copytree('/a/wt6/examples',W/'ex')
for p in sorted((W/'ex').rglob('*.kicad_pro')):
    s=p.with_suffix('.kicad_sch')
    if not s.exists(): continue
    it=json.loads((p.parent/'intent.json').read_text())
    b=check_board(str(s),intent=it,skip=['erc','drawing','pcb','copper'])
    print('##',p.stem,b.get('status'))
    for k,v in b['sections'].items():
        print('  ',k,v.get('status'),(v.get('why') or '')[:900]); 
        for f in v.get('failures') or []: print('      FAIL',f[:260])
    print('  NLA',[x[-400:] for x in b['not_looked_at'] if x.startswith('resistor power')])
