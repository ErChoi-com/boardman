import sys; sys.path.insert(0,'/a'); import fz,random
# corner arithmetic, then a change made right after a late slice (3 sources)
w=0;neg=0
for i in range(200000):
    r=random.Random(i); f=10**r.uniform(0,7); d=r.choice([.001,.999,1/65536,1-1/65536,r.random()]); P=1/f; e=min(r.choice([1e-9,1e-8,2e-8,1.]),P/20); es=r.uniform(0,10)
    h=max(d*P-e,e/2); l=P-h-2*e; td,tr,tf,pw=es-l/2,l/2+e,h/2+e,h/2
    c=[td+tr,td+tr+pw,td+tr+pw+tf,td+P]; want=[es+e,es+e+h/2,es+h+2*e,es+P-l/2]
    w=max(w,max(abs(a-b) for a,b in zip(c,want))); neg+=l<=0; assert min(tr,tf,pw)>0
print("corner error max s",w,"low<=0:",neg)
N,O=fz.load('new'),fz.load('old')
import collections
for nm,m in(("old",O),("new",N)):
  late=[];g=5e-4;big=[]
  for i in range(60):
    r=random.Random(i)
    with m.Stepper(["* x","Vp a 0 pulse(0 0 0 1n 1n 250u 500u)","R1 a 0 1k","Vq q 0 pulse(0 0 0 1n 1n 250u 500u)","R2 q 0 1k"],["v(a)","v(q)"],tstop=1e4,tmax=g/10,grid=g) as s:
        f=r.uniform(2e4,1e5); s.step(g,pulses={"vp":(0.,1.,f,.4,2e-8),"vq":(0.,0.,1e3,1.,1e-9)})
        for k in range(2,150):
            s.step(k*g)
            if s.t-k*g>2.5e-9:
                L=s.t-k*g; t0=s.t; es=s.edge_start; f2=2e4*r.uniform(.9,1.1); sh=(es,2e-8,2e-8,.3/f2-2e-8,1/f2)
                q=s.step((k+1)*g,pulses={"vq":(0.,1.,f2,.3,2e-8)}); late.append((round(L*1e9),round(1e3*(q["v(q)"]["mean"]-fz.area(sh,t0,s.t)/(s.t-t0)),2))); break
  print(nm,"late then other source changed: (late ns, mean error mV of 1 V)",late)
