import sys,os,json,random
D=os.path.dirname(os.path.abspath(__file__))+"/"; sys.path[:0]=[D,D+".."]
os.environ["DUMP"]=D+"d.txt"; import sp
net=["* pwm into an RC","Vp a 0 pulse(0 0 0 1n 1n 250u 500u)","R1 a b 1k","C1 b 0 1n"]
for i in range(20): net+=[f"Rm{i} b m{i} 1meg",f"Rn{i} m{i} 0 1meg"]
def one(c):
    open(D+"d.txt","w"); g=5e-4; out=[]
    with sp.Stepper(net,["v(a)"],tstop=1e4,tmax=g/10,grid=g) as s:
        for k in range(1,c["start"]+1): s.step(k*g,pulses={"vp":(0.0,0.0,1e3,1.0,1e-9)} if k==1 else None)
        t0=c["start"]*g+s.gap
        def high(t):
            n,p=divmod(max(t-t0,0)*c["freq"],1.0); return (n*c["duty"]+min(p,c["duty"]))/c["freq"]
        for k in range(c["start"]+1,c["start"]+5):
            r=s.step(k*g,pulses={"vp":(0.0,3.3,c["freq"],c["duty"],10e-9)} if k==c["start"]+1 else None)
            out.append(r["v(a)"]["mean"]-3.3*(high(k*g)-high((k-1)*g))/g)
    big=[]
    for line in open(D+"d.txt"):
        p=json.loads(line)
        big+=[(a,b) for a,b in zip(p,p[1:]) if abs(b[1]-a[1])>.05 and b[0]-a[0]>1.2e-8]
    return out,big
def case(seed):
    rng=random.Random(seed); return {"freq":rng.choice([1e3,20e3,48e3,100e3])*rng.uniform(.9,1.1),"duty":round(rng.uniform(.05,.95),3),"start":rng.randrange(1,4)}

def edges(c):
    """each edge of the wave that has no time point at its start or its end"""
    P=1/c["freq"]; t0=c["start"]*5e-4+1e-8; L=[json.loads(x) for x in open(D+"d.txt")][c["start"]:]
    ts=[p[0] for l in L for p in l]; import bisect; out=[]
    for n in range(int(4*5e-4/P)):
        for nm,o in (("rise0",0),("rise1",1e-8),("fall0",c["duty"]*P),("fall1",c["duty"]*P+1e-8)):
            t=t0+n*P+o; i=bisect.bisect(ts,t); near=min((x-t for x in ts[max(i-1,0):i+1]),key=abs)
            if abs(near)>1e-11 and t<ts[-1]: out.append((n,nm,near,[x-t for x in ts[max(i-4,0):i+3]]))
    return out
for m in ("now","none","fall"):
    os.environ["MARK"]=m; c={'freq':105159.08805880605,'duty':0.429,'start':2}
    print("==",m,"CI case",one(c)); e=edges(c); print(len(e),"edges without a point"); [print("  ",x) for x in e[:6]]
    worst=[]
    for seed in range(int(sys.argv[1])):
        c=case(seed)
        try: o,b=one(c)
        except Exception as x: o,b=[9],[str(x)[:200]]
        worst.append((max(map(abs,o)),seed,c,[round(x*1e3,3) for x in o],len(edges(c)),b[:1]))
    worst.sort(key=lambda x:-x[0]); print("over 5 mV:",sum(w[0]>.005 for w in worst),"over 1 mV:",sum(w[0]>.001 for w in worst))
    for w in worst[:4]: print("  ",w)
