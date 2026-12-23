import subprocess,sys,collections,os
sys.path[:0]=['/repo','/repo/tests']
s=open('/repo/tests/test_storage.py').read(); i=s.index('_CRASH = """')+12; src=s[i:s.index('"""',i)].format(root='/repo')
c=collections.Counter()
for n in range(20):
    for v in ('plain','keep','save','hold','hold keep','hold save'):
        r=subprocess.run([sys.executable,'-c',src,v],capture_output=True,text=True,env=os.environ|{'MALLOC_PERTURB_':'165'}); c[v,r.returncode,'END' in r.stdout]+=1
print(*c.items(),sep='\n')
