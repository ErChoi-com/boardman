import sys,json; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/ci'); import fit,setup
now=[t.strip() for t in open(fit.S/'col/merged.txt')]; un={fit.file(t) for t in now if t not in fit.local}
print('files with tests not timed here:',sorted(un))
out={}
for o,name in(('ubuntu','ubuntu-24.04'),('windows','windows-2022')):
    s,_=fit.fit(o,True); sc,su,_=setup.info(o); s.update(sc); out[name]={f:round(v,1) for f,v in sorted(s.items())}
    print(name,'total',round(sum(s.values())),[(f[6:-3],round(v)) for f,v in sorted(s.items(),key=lambda x:-x[1])[:16]])
json.dump(out,open(fit.S/'times.json','w'),indent=1)
