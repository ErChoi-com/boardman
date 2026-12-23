import re,runpy,sys,random
p=open(sys.argv[1]).read().replace('        res = {}\n','        if t_end>0:\n            v_=vec("v(a)"); print("PTS",[(ts[i],v_.vrealdata[max(last_i-1,0)+i]) for i in range(len(ts))],file=open("/a/pts%s.txt"%os.environ.get("TAG",""),"a"))\n        res = {}\n',1)
open('/tmp/cs_trace.py','w').write(p)
sys.argv=['x','/tmp/cs_trace.py']; g=runpy.run_path('/a/pwm.py',run_name='m')
seed=int(__import__('os').environ['SEED']); c=g['case'](random.Random(seed)); print(c, g['run'](c))
pts=[]
for l in open('/a/pts%s.txt'%__import__('os').environ.get("TAG","")): pts+=eval(l[4:])
gr=5e-4; k=c['start']; t0=k*gr+max(1e-9,gr/10*2e-4); per=1/c['freq']
sl=[x for x in pts if x[0]>=k*gr-1e-12]; sl=sorted(set(sl))
corners=lambda n:[t0+n*per+d for d in (0,1e-8,c['duty']*per,c['duty']*per+1e-8)]
T=[x[0] for x in sl]; miss=[0]*4; N=int(1.5e-3/per)
import bisect
for n in range(N):
    for j,x in enumerate(corners(n)):
        i=bisect.bisect(T,x-1e-13); 
        if i>=len(T) or T[i]-x>1e-12: miss[j]+=1
print('periods',N,'corners without a time point (rise start,end, fall start,end):',miss)
for n in range(3):
    cs=corners(n); print('corners us',[round(x*1e6,5) for x in cs]); print([(round(t*1e6,5),round(v,3)) for t,v in sl if cs[0]-3e-8<=t<=cs[0]+per-3e-8][:60])
