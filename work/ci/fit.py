"""Per-file CI seconds: every run's 72-test blocks share out a block's real time in the local proportions, corrected per
file by fitting all runs together."""
import json,re,sys,glob,collections,datetime as D
from pathlib import Path
S=Path('/tmp/claude-0/s/507577342354/scratchpad/ci')
local={}
for f in ('p0','p1','new'):
    p=S/f'm/{f}.jsonl'
    if p.exists():
        for l in p.open(): r=json.loads(l); local[r['id']]=r['total']
file=lambda t:t.split('::')[0]
def runs(osname):
    out=[]
    for lg in sorted((S/'logs').glob(f'*-{osname}.log')):
        r=lg.name.split('-')[0]; ids=[t.strip() for t in open(S/f'col/{r}.txt')]
        ts=lambda l:D.datetime.fromisoformat(l[:19]).timestamp()+float('0.'+l[20:26])
        t=[];start=None; n=0
        for l in lg.open(encoding='utf-8-sig',errors='replace'):
            if '-m pytest tests/test_*.py' in l and '##[group]' in l: start=ts(l)
            m=re.match(r'\S+Z ([.FEsxX]+)\s+\[ *(\d+)%\]',l)
            if m: n+=len(m[1]); t.append((ts(l),n))
        blocks=[];a,k=start,0
        for x,m in t: blocks.append((x-a,ids[k:m])); a,k=x,m
        tot=re.findall(r'in ([\d.]+)s',lg.read_text(errors='replace'))
        out.append((r,blocks,n,len(ids)))
    return out
med=lambda v:sorted(v)[len(v)//2]
def fit(osname,show=False):
    R=runs(osname); fs={file(t) for _,b,*_ in R for _,ids in b for t in ids}|{file(t.strip()) for t in open(S/'col/merged.txt')}
    dflt=5.0; w=collections.defaultdict(lambda:1.0); speed={r:1.0 for r,*_ in R}
    L=lambda t:local.get(t,dflt)
    data=[(r,dt,collections.Counter()) for r,bs,*_ in R for dt,_ in bs]; i=0
    for r,bs,*_ in R:
        for dt,ids in bs:
            for t in ids: data[i][2][file(t)]+=L(t)
            i+=1
    for it in range(400):       # multiplicative updates of file factors and run speeds
        num=collections.Counter();den=collections.Counter();sn=collections.Counter();sd=collections.Counter()
        for r,dt,c in data:
            pred=speed[r]*sum(v*w[f] for f,v in c.items()); ratio=dt/pred if pred else 1
            for f,v in c.items():
                share=speed[r]*v*w[f]/pred if pred else 0; m=dt*share; num[f]+=m; den[f]+=speed[r]*v*w[f]
            sn[r]+=dt; sd[r]+=pred
        for f in num: w[f]*=(num[f]/den[f])**.7 if den[f] else 1
        for r in speed: speed[r]*=(sn[r]/sd[r])**.7
        g=1.0
        for s in speed.values(): g*=s**(1/len(speed))
        for r in speed: speed[r]/=g
        for f in num: w[f]*=g
    now=[t.strip() for t in open(S/'col/merged.txt')]; sec=collections.Counter()
    known={f for *_,c in data for f in c}; allw=sum(w[f]*L(t) for t in now for f in [file(t)] if f in known)/sum(L(t) for t in now if file(t) in known)
    for t in now: f=file(t); sec[f]+=L(t)*(w[f] if f in known else allw)
    if show:
        errs=[abs(speed[r]*sum(v*w[f] for f,v in c.items())/dt-1) for r,dt,c in data if dt>30]
        print(osname,'runs',[(r,round(sum(dt for dt,_ in b)),n,k,round(speed[r],2)) for r,b,n,k in R]); print(' block error median %.1f%% worst %.0f%%'%(100*med(errs),100*max(errs)),'| typical run now %.0f s'%sum(sec.values()),'| not in any CI run:',[f for f in sec if f not in known])
    return dict(sec),speed
if __name__=='__main__':
    for o in('ubuntu','windows'):
        s,_=fit(o,True); print('  ',[(f[11:-3],round(v)) for f,v in sorted(s.items(),key=lambda x:-x[1])[:22]])
