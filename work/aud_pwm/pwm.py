import sys,importlib.util,random,shutil
src=sys.argv[1]
sp=importlib.util.spec_from_file_location("cs",src);cs=importlib.util.module_from_spec(sp);sys.modules["cs"]=cs;sp.loader.exec_module(cs)
cs.ngspice_lib=lambda:"libngspice.so.0"
cs.codemodels=lambda l:[]
net=["* pwm into an RC","Vp a 0 pulse(0 0 0 1n 1n 250u 500u)","R1 a b 1k","C1 b 0 1n"]
for i in range(20): net+=[f"Rm{i} b m{i} 1meg",f"Rn{i} m{i} 0 1meg"]
def run(c):
    g=5e-4; errs=[]
    with cs.Stepper(net,["v(a)"],tstop=1e4,tmax=g/10,grid=g) as s:
        for k in range(1,c["start"]+1): s.step(k*g,pulses={"vp":(0.0,0.0,1e3,1.0,1e-9)} if k==1 else None)
        t0=c["start"]*g+s.gap
        def high(t):
            n,p=divmod(max(t-t0,0.0)*c["freq"],1.0); return (n*c["duty"]+min(p,c["duty"]))/c["freq"]
        for k in range(c["start"]+1,c["start"]+5):
            r=s.step(k*g,pulses={"vp":(0.0,3.3,c["freq"],c["duty"],10e-9)} if k==c["start"]+1 else None)
            errs.append((r["v(a)"]["mean"]-3.3*(high(k*g)-high((k-1)*g))/g)*1e3)
            if abs(s.t-k*g)>g/10*5e-5: print("off grid",c,k,(s.t-k*g)*1e9,"ns")
    return errs
def case(rng): return {"freq":rng.choice([1e3,20e3,48e3,100e3])*rng.uniform(.9,1.1),"duty":round(rng.uniform(.05,.95),3),"start":rng.randrange(1,4)}
if __name__=="__main__":
    from concurrent.futures import ThreadPoolExecutor
    a,b=int(sys.argv[2]),int(sys.argv[3])
    def one(i):
        c=case(random.Random(i))
        try: return i,c,run(c)
        except Exception as e: return i,c,str(e)[:200]
    with ThreadPoolExecutor(3) as ex: res=list(ex.map(one,range(a,b)))
    bad=[r for r in res if isinstance(r[2],str) or max(map(abs,r[2]))>0.2]
    print(src,"cases",len(res),"over 0.2 mV:",len(bad),"worst mV",max((max(map(abs,r[2])) for r in res if not isinstance(r[2],str)),default=None))
    for r in sorted(bad,key=lambda r:-(max(map(abs,r[2])) if not isinstance(r[2],str) else 1e9))[:12]: print(r[0],r[1],r[2] if isinstance(r[2],str) else [round(x,2) for x in r[2]])
