import sys,json,shutil
from pathlib import Path
sys.path.insert(0,sys.argv[1]); sys.path.insert(0,'/o')
import kicad_mcp
from val import good_board,HEADER2,schematic
from kicad_mcp import design_check as D, stress as ST, circuit_props as CP, copper_check as CC
W=Path('/tmp/l'); shutil.rmtree(W,ignore_errors=True)
pcb=good_board(W/'p'); sch=str(pcb.with_suffix('.kicad_sch')); p=Path(sch); t0=p.read_text()
def fit(*refs):
    t=t0
    for r in refs:
        at=t.index(f'"Reference" "{r}"');h=t.rindex('(dnp no)',0,at);t=t[:h]+'(dnp yes)'+t[h+8:]
    p.write_text(t)
FE={'copper':{'feeds':{'+3V3':'J1','GND':'J1'}}}
def go(n,refs,it):
    fit(*refs); keep=json.dumps(it)
    try:
        s=D.check_board(sch,it)['sections']; st=ST.check_stress(sch,it)
        print('##',n,'| copper',s['copper']['status'],s['copper']['failures'][:3],[w['why'][:90] for w in s['copper']['warnings'] if isinstance(w,dict) and w['check']=='load'],'| stress',s['stress']['status'],s['stress']['failures'][:2],[w for w in s['stress']['warnings'] if 'fitted' in w],'rails',{k:v.get('i_a') for k,v in st['power']['rails'].items()},'mutated' if json.dumps(it)!=keep else '',flush=True)
    except Exception as e: print('##',n,'EXC',type(e).__name__,str(e)[:300],flush=True)
go('finding3',['R1'],{'loads':{'+3V3':{'R1':.05,'C1':.01}},**FE})
go('all fitted',[],{'loads':{'+3V3':{'R1':.05,'C1':.01}},**FE})
go('all named unfitted',['R1','C1'],{'loads':{'+3V3':{'R1':.05,'C1':.01}},**FE})
go('slash key',['R1'],{'loads':{'/+3V3':{'R1':.05,'C1':.01}},**FE})
go('number',['R1'],{'loads':{'+3V3':.05},**FE})
go('feed unfitted',['J1'],{'loads':{'+3V3':{'R1':.05}},**FE})
go('no feeds, J1 unfitted',['J1'],{'loads':{'+3V3':{'R1':.05}}})
go('two rails',['J2'],{'loads':{'+3V3':{'R1':.05},'SIG':{'J2':.01}},'rails':{'SIG':3.0},**FE})
