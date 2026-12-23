import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad')
from audit_dump import load
import glob,os
def fs(d,n):
    for k,v in d.items():
        if k=='fieldset/'+n:
            out={}
            for f in v.get('fields',[]): out[f['name']]=(str(f['bit_offset']),f['bit_size'],f.get('array',{}).get('len') if f.get('array') else None)
            return out
adcs=sorted(os.path.basename(x)[:-5] for x in glob.glob('/tmp/claude-0/s/507577342354/scratchpad/audit_src/stm32-data/data/registers/adc_*.yaml'))
for a in adcs:
    d=load(a)
    print('##',a)
    for k,v in d.items():
        if k.startswith('block/'):
            print('  ',k,' '.join(f"{i['name']}@{i['byte_offset']:x}" for i in v['items']))
    for r in ('SR','CR2','CR','ISR'):
        x=fs(d,r)
        if x: print('  ',r,' '.join(f"{n}:{o}" for n,(o,s,l) in x.items()))
