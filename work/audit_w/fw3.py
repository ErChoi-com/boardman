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
import subprocess
for pat,cpu in ():
  pass
for pat,cpu in ():
    b=F.FW.renode_bases(cpu); print(cpu,pat,''.join(sorted(k[-1] for k,(t,a) in b.items() if k.startswith('gpioPort') and 'STM32_GPIO' in t)), sorted(k for k in b if k.startswith('timer'))[:20])
def go(tag,edits,bases):
    n[0]+=1; d=T._mutant(work,n[0],edits); subprocess.run(['sh',str(d/'build.sh')],check=True,capture_output=True)
    s={**spec(bases),'dir':d}; lib=F.host_build(s)
    rows,_=F.embedded_layer(s,cases=1,shrink_runs=0,logic_lib=lib); show(tag,rows)
real=F.FW.renode_bases
full=real('stm32f072'); nt={k:v for k,v in full.items() if k!='timer3'}
# chip-only PWM fault: ELF sets 100 % duty, PC build doesn't
hal=(T.EX/'firmware/hal.c').read_text(); l=next(x for x in hal.splitlines() if 'TIM3_CCR1 = (RUMBLE' in x); print(l)
e=[('hal.c',l,'#ifdef TW_HOST\n'+l+'\n#else\n    TIM3_CCR1 = RUMBLE_ARR + 1u;\n#endif')]
go('chip-only 100% PWM, timer known',e,full); go('chip-only 100% PWM, timer unknown',e,nt)
