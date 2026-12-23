import sys; from unittest.mock import MagicMock
for m in ('wx','pcbnew'): sys.modules[m]=MagicMock()
R='/tmp/claude-0/s/507577342354/scratchpad/audit_tt'
sys.path[:0]=[R,'/tmp/claude-0/s/507577342354/scratchpad/py313',R+'/tests']; sys.dont_write_bytecode=True
import tempfile,shutil; from pathlib import Path
import test_fw_props as T; F=T.F
work=Path(tempfile.mkdtemp())
def show(tag,rows,only=None):
    print('##',tag)
    for r in rows:
        if only and not any(o in r['name'] for o in only): continue
        print('  ',r['passed'],'|',r['name'][:75],'|',(r.get('missing') or r.get('failure') or '')[:200].replace('\n',' '))
def spec(bases):
    F.FW.renode_bases=lambda cpu:bases
    return T._spec()
n=[0]
def mut(*e):
    n[0]+=1; return T._mutant(work,n[0],e)
sp=spec(T.F072); show('baseline',F.logic_layer(sp,None,seeds=range(15))[0])
# A: a port that holds pins but no buttons missing
btnports={b['pin'][1] for b in sp['buttons']}; print('button ports',btnports,'pins',sorted(sp['pins']))
# rule naming an output that is no capped PWM pin, plus a genuine fault
import re
r=[x for x in sp['rules']]; print(r)
for label,e in {'clean':[], 'B clears A':[T.LOGIC_MUTANTS[4][1:4]], 'debounce 1':[T.LOGIC_MUTANTS[0][1:4]]}.items():
    d=mut(*e)
    bad={**sp,'dir':d,'rules':[{**r[0],'text':'tw-rule: START => PA8 = max','inputs':[r[0]['inputs'][0]],'output':'PA8'}]}
    show('unreadable rule, '+label,F.logic_layer(bad,None,seeds=range(30))[0])
