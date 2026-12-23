from r6 import *
import shutil
r24={"rails":{"+24V":24},"loads":{"+24V":0}}
go('MAX9744 BOOTL cap to GND',{"U1":("Amplifier_Audio:MAX9744","MAX9744"),"C1":"10n 35V"},{"X":["C1.1"],"GND":["C1.2"]},None,board=False)
print(__import__('subprocess').run(['python3','/a/scripts/show.py','DRV8412','MAX9744'],capture_output=True,text=True).stdout[:2500])
shutil.copytree('/a/wt6/examples',W/'ex')
for p in sorted((W/'ex').rglob('*.kicad_pro')):
    s=p.with_suffix('.kicad_sch')
    if not s.exists(): continue
    its=[f for f in p.parent.glob('*.json') if 'intent' in f.name]
    it=json.loads(its[0].read_text()) if its else None
    print('##',p.relative_to(W),[f.name for f in its])
    try:
        r=check_voltages(str(s)); print('  CV',r['status'],r['violations'],'\n   ',(r.get('why') or '')[:3000])
        r=check_stress(str(s),it); print('  ST',r['status'],[f for f in r['findings'] if not f['ok']],'at most:',[(f['part'],f['value'],f['formula'][:80]) for f in r['findings'] if 'at most' in f['formula']],'needs',[(x['part'],x['power_path'],x.get('gap')) for x in r['needs']])
    except Exception as e: print('  EXC',type(e).__name__,str(e)[:300])
