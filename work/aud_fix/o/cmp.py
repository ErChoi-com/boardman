import json,glob,re
for f in sorted(glob.glob('/tmp/claude-0/s/507577342354/scratchpad/aud_fix/o/demo/new__*')):
    a=json.load(open(f));b=json.load(open(f.replace('new__','old__')));k=f.split('new__')[1][:-5]
    if 'EXC' in a['cb'] or 'EXC' in b['cb']: print(k,a['cb'].get('EXC'),b['cb'].get('EXC')); continue
    for s in a['cb']['sections']:
        x,y=a['cb']['sections'][s],b['cb']['sections'][s]
        n=lambda l:{re.sub(r"/tmp/p/(new|old)","",str(i)) for i in l}
        for q in('failures','warnings'):
            p,m=n(x[q])-n(y[q]),n(y[q])-n(x[q])
            if p or m: print(k,s,q,'+',[i[:330] for i in sorted(p)][:5],len(p),'-',[i[:330] for i in sorted(m)][:5],len(m))
        if x['status']!=y['status'] or x.get('why')!=y.get('why'): print(k,s,y['status'],'->',x['status'],'|',str(y.get('why'))[:200],'->',str(x.get('why'))[:350])
