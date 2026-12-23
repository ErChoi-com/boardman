import json,sys,collections
from pathlib import Path
S=Path('/tmp/claude-0/s/507577342354/scratchpad/ci'); rows=[json.loads(l) for f in ('p0','p1') for l in open(S/f'm/{f}.jsonl')]
def kind(l):
    if l.startswith('kicad-cli'): return l
    return l
if len(sys.argv)>1: rows=[r for r in rows if sys.argv[1] in r['id']]
tot=sum(r['total'] for r in rows); print(len(rows),'tests',round(tot),'s')
for r in sorted(rows,key=lambda r:-r['total'])[:int(sys.argv[2]) if len(sys.argv)>2 else 25]:
    c=collections.Counter()
    for l,s,_ in r.get('children',[]): c[l]+=s
    n=collections.Counter(l for l,*_ in r.get('children',[]))
    print(f"{r['total']:7.1f} {r['id'][6:]}  child {sum(c.values()):.0f}: "+', '.join(f"{k} x{n[k]} {v:.0f}" for k,v in c.most_common(3)))
c=collections.Counter(); n=collections.Counter()
for r in rows:
    for l,s,_ in r.get('children',[]): c[l]+=s; n[l]+=1
print('children:',[(k,n[k],round(v)) for k,v in c.most_common(12)])
keys=collections.defaultdict(list)
for r in rows:
    for l,s,k in r.get('children',[]):
        if k: keys[k].append(s)
print('kicad-cli calls',sum(map(len,keys.values())),'identical repeats',sum(len(v)-1 for v in keys.values()),'taking',round(sum(sum(sorted(v)[:-1]) for v in keys.values())))
