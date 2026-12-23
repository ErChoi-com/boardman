import sys; sys.path[:0]=['.','tests']
import glob,shutil,tempfile,os
from pathlib import Path
from kicad_mcp.stress import check_stress
from kicad_mcp.check_voltages import check_voltages
from kicad_mcp.design_check import check_design,check_board,worst_case
import json
import test_board_e2e as E
root=os.getcwd()
which=sys.argv[1:]
for name in which:
    if name=='sense': os.chdir(tempfile.mkdtemp()); s=str(E._project()['sch'])
    else:
        p=Path(root)/'examples'/{'gamepad':'gamepad-two-stick/board/gamepad','nodex':'NodeX-F407/NodeX-F407/NodeX-F407'}[name]; d=Path(tempfile.mkdtemp())/'p'; shutil.copytree(p.parent,d); s=str(d/(p.name+'.kicad_sch'))
    for f in (check_voltages,check_stress,check_design):
        r=f(s); print('##',name,f.__name__,r['status'],'|',r.get('why','')[:1500])
        if 'findings' in r: print('   bad',[(x['check'],x['part'],x['value'],x.get('limit',x.get('want'))) for x in r['findings'] if not x['ok']]); print('   caps',[(x['part'],x['value'],x['limit'],x['formula'][-22:]) for x in r['findings'] if x['check']=='cap_voltage'])
        else: print('   bad',r['violations'])
    r=check_board(s,skip=['erc','drawing','pcb','copper','analog','signals'])
    print('##',name,'board',r['status']); 
    for k,v in r['sections'].items():
        if not v.get('skipped'): print('   ',k,v['status'],v.get('why','')[:900],'| fails',v['failures'][:9])
