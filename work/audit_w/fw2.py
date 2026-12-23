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
real_bases=F.FW.renode_bases
sp=spec(T.F072)
one=("logic.c","if (++d->count[i] >= DEBOUNCE_SAMPLES) {","if (++d->count[i] >= (i == 9 ? 1u : DEBOUNCE_SAMPLES)) {")
import re
txt=(T.EX/'firmware/logic.c').read_text(); print([l for l in txt.splitlines() if 'DEBOUNCE' in l])
old=next(l for l in txt.splitlines() if 'DEBOUNCE_SAMPLES' in l)
for b in range(14):
    d=mut(("logic.c",old,old.replace('DEBOUNCE_SAMPLES',f'(i == {b}u ? 1u : DEBOUNCE_SAMPLES)')))
    out=[]
    for rl in (sp['rules'],[{'text':'tw-rule: BTN_START => PA8 = 1','inputs':['SW10'],'output':'PA8','value':'1'}]):
        rows=F.logic_layer({**sp,'dir':d,'rules':rl},None)[0]
        out.append({r['name'][:20]:(r['passed'],(r.get('missing')or'')[:60]) for r in rows if r['passed'] is not True})
    print('button',b,'glitch | good rule:',out[0],'| PA8 rule:',out[1])
# B partial ports
for nm,bases in (('all ports',T.F072),('no port C',{k:v for k,v in T.F072.items() if k!='gpioPortC'})):
    s=spec(bases); s['pins']={**s['pins'],'PC13':{'function':'GPIO_Output','label':'LED','dir':'out','pull':'up'}}
    show('PC13 out+pull-up never set by firmware, '+nm,F.logic_layer(s,None,seeds=range(5))[0],['matches the pin map','running setup','nothing after']); print('missing',s['missing'],s['no_regs'],s['no_pins'])
# C partly + failure
s=spec(T.GPIO_ONLY)
for name,f,o,nn,why in T.LOGIC_MUTANTS:
    rows=F.logic_layer({**s,'dir':mut((f,o,nn))},None,seeds=range(30))[0]
    print(name[:30],'|',[r['passed'] for r in T._row(rows,name)],'any False:',any(r['passed'] is False for r in rows))
