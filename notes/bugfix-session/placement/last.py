import sys,json,os,re;sys.path[:0]=['/w','/w/tests']
import kicad_mcp
from pathlib import Path
from kicad_mcp import design_check as D, fab as F
from test_order_matches_schematic import add_symbol,label_pin,create_project
from types import SimpleNamespace as NS
import tempfile
call=lambda f,*a,**k:getattr(f,'fn',f)(*a,**k)
for ns in (['VSS','VDD'],['+5V','VCC','VBAT','AGND','VSSA'],['SS'],['CS'],['LED_A','LED_B'],['MOTOR_A','MOTOR_B'],['OUTP','OUTN'],['VP','VN'],['SW'],['LIN'],['ESP_EN']):
    print(ns,D._pairs(ns),[n for n in ns if D._SIGNAL_NAME.search(n.upper()) or D._BUS_NAME.search(n.upper())])
def erc(p):
    r=call(F.fab_package,p['board'],waive=[c for c in F.CHECKS if c!='erc']);return [(x['why'][:230],x['fix'][-90:]) for x in r.get('blocked_by',[]) if x['code']=='erc'] or 'let through'
w=Path(tempfile.mkdtemp())
def mk(n):
    p=create_project(str(w/n),n);s=p['schematic']
    for i,r in enumerate(('R1','R2')):
        add_symbol(s,'Device:R',50.8+25.4*i,50.8,ref=r,value='10k')
        for pin,net in (('1','A'),('2','B')): label_pin(s,f'{r}.{pin}',net)
    return p
p=mk('g');print('one name',erc(p));label_pin(p['schematic'],'R1.1','GLOB',kind='global');print('local+global',erc(p))
p=mk('j');label_pin(p['schematic'],'R1.1','OTHER');print('two local',erc(p))
from kicad_mcp.cli_tools import run_erc
call(run_erc,p['schematic'])
rf=Path(p['schematic']).with_suffix('.erc.json');rep=json.loads(rf.read_text())
v,=[v for s in rep['sheets'] for v in s['violations'] if v['type']=='multiple_net_names']
at=[str(round(v['items'][0]['pos'][k]*1e4)) for k in 'xy'];pro=Path(p['schematic']).with_suffix('.kicad_pro');d=json.loads(pro.read_text())
d.setdefault('erc',{})['erc_exclusions']=[['|'.join(['multiple_net_names',*at,*(i['uuid'] for i in v['items']),rep['sheets'][0]['uuid_path'],'','']),'meant']]
pro.write_text(json.dumps(d));print('excluded',erc(p))
label_pin(p['schematic'],'R2.2','THIRD');print('another join',erc(p))
