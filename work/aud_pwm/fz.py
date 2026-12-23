"""fz.py old|new kind a b  -> json lines"""
import sys,importlib.util,random,json,math
from concurrent.futures import ThreadPoolExecutor
H=sys.path[0]
def load(p):
    sp=importlib.util.spec_from_file_location("cs_"+p,f"{H}/{p}.py");m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m)
    m.ngspice_lib=lambda:LIB; m.codemodels=lambda l:[]; return m
import os
LIB=os.environ.get("L","libngspice.so.0")
def F(sh,t):
    """integral of (v-lo)/(hi-lo) from td to t"""
    td,tr,tf,pw,per=sh
    x=t-td
    if x<=0: return 0.
    n=math.floor(x/per); x-=n*per
    def f(x):
        a=0
        a+=min(x,tr)**2/2/tr
        if x>tr: a+=min(x-tr,pw)
        if x>tr+pw:
            y=min(x-tr-pw,tf); a+=y-y*y/2/tf
        return a
    return n*f(per)+f(x)
def area(sh,a,b): return F(sh,b)-F(sh,a)
def dut(r): return r.choice([.001,.999,.01,.99,r.uniform(.02,.98),r.uniform(.02,.98),r.uniform(.02,.98)])
def frq(r,g):
    f=10**r.uniform(1,6.3); return min(f,2000/g)
def mk(kind,r):
    g=r.choice([1e-4,5e-4,5e-4,1e-3,5e-3]); n=3 if kind=="multi" else 1
    ks=r.randrange(0,4); c=dict(g=g,n=n,ev=[],N=ks+5)
    e=r.choice([10e-9,20e-9,20e-9,1.])
    if kind=="cosim": c["g"]=g=5e-4; e=20e-9
    if kind in("big","re2","late"):
        T=r.choice([500,1e3,2e3,5e3,1e4,2e4,25e3,5e4,1e5,r.uniform(1e3,1e5)]); D=lambda:r.choice([r.randrange(1,256)/256,r.randrange(1,100)/100])
        c["g"]=5e-4; c["ev"]=[(ks,0,T,D(),20e-9)]
        if kind=="big": c["g"]=r.choice([1e-3,2e-3,3e-3,4e-3,5e-3,1e-2])
        if kind=="re2":
            c["ev"]=[(ks+j,0,T,D(),20e-9) for j in range(8)]; c["N"]=ks+9
        if kind=="late": c["ev"]=[(ks,0,r.uniform(1e3,1e5),D(),20e-9)]; c["N"]=ks+100
        return c
    for s in range(n):
        if kind in("one","multi"): c["ev"].append((ks if n==1 else r.randrange(0,3),s,frq(r,g),dut(r),e))
        elif kind=="cosim": c["ev"].append((ks,s,r.choice([500,1e3,2e3,5e3,1e4,2e4,25e3,5e4,1e5,r.uniform(1e2,1e5)]),r.choice([r.randrange(1,256)/256,r.randrange(1,100)/100]),e))
        elif kind=="re":
            f=frq(r,g)
            for j in range(4): 
                c["ev"].append((ks+2*j,s,f,r.choice([dut(r),dut(r),dut(r),0.,1.]),e))
                if r.random()<.3: f=frq(r,g)
            c["N"]=ks+10
    return c
def run(cs,c):
    g=c["g"]; n=c["n"]
    net=["* x"]+[x for i in range(n) for x in (f"Vp{i} a{i} 0 pulse(0 0 {g/2} {g/2} {g/8} {max(1e-9,g/10*2e-4)} {g})",f"R{i} a{i} b{i} 1k",f"C{i} b{i} 0 1n")]
    errs=[];off=[];pts=[];cur=[None]*n
    with cs.Stepper(net,[f"v(a{i})" for i in range(n)],tstop=1e4,tmax=g/10,grid=g) as s:
        for k in range(c["N"]):
            p={}
            for (kk,i,f,d,e) in c["ev"]:
                if kk==k:
                    p[f"vp{i}"]=(0.,3.3,f,d,e); per=1/f; ee=min(e,per/20)
                    cur[i]=d if d in(0.,1.) else (s.edge_start,ee,ee,max(d*per-ee,ee/2),per)
            t0=s.t; p0=s.points
            r=s.step((k+1)*g,pulses=p or None)
            pts.append(s.points-p0); off.append((s.t-(k+1)*g)*1e9)
            for i in range(n):
                w=cur[i]; m=0. if w is None else 3.3*w if isinstance(w,float) else 3.3*area(w,t0,s.t)/(s.t-t0)
                errs.append((r[f"v(a{i})"]["mean"]-m)*1e3)
    return dict(e=max(map(abs,errs)),errs=[round(x,3) for x in errs],off=max(map(abs,off)),offs=off if max(map(abs,off))>2.5 else [],pts=sum(pts))
if __name__=="__main__":
    kind,a,b=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]); O,N=load(os.environ.get("O","old")),load(os.environ.get("N","new"))
    def one(i):
        c=mk(kind,random.Random(f"{kind}{i}")); o={}
        for nm,m in(("old",O),("new",N)):
            try:o[nm]=run(m,c)
            except Exception as x:o[nm]=dict(e=1e9,err=str(x)[:200],pts=0,off=0,errs=[])
        return i,c,o
    with ThreadPoolExecutor(2) as ex: R=list(ex.map(one,range(a,b)))
    for nm in("old","new"):
        es=sorted(x[2][nm]["e"] for x in R)
        print(kind,nm,"n",len(R),"fail",sum(e>=1e9 for e in es),"med %.4g p90 %.4g p97 %.4g max %.4g mV"%tuple(es[min(len(es)-1,int(q*len(es)))] for q in(.5,.9,.97,1)),">0.5:",sum(e>.5 for e in es),"off-grid>2.5e-6*g:",sum(x[2][nm]["off"]>x[1]["g"]*5e-6*1e9 for x in R),"maxoff ns",max(x[2][nm]["off"] for x in R),"points",sum(x[2][nm]["pts"] for x in R))
    rat=[x[2]["new"]["pts"]/x[2]["old"]["pts"] for x in R if x[2]["old"]["pts"] and x[2]["new"]["pts"]]
    print("points ratio new/old min %.2f max %.2f"%(min(rat),max(rat)))
    for g in sorted({x[1]["g"] for x in R}):
        S=[x for x in R if x[1]["g"]==g]
        print(" slice",g,"n",len(S),*(f"{nm}: >0.5mV {sum(x[2][nm]['e']>.5 for x in S)} >5mV {sum(x[2][nm]['e']>5 for x in S)} mean {sum(min(x[2][nm]['e'],1e3) for x in S)/len(S):.3g} max {max(x[2][nm]['e'] for x in S):.4g}" for nm in("old","new")), "worse(by>.5)",sum(x[2]["new"]["e"]>x[2]["old"]["e"]+.5 for x in S),"better",sum(x[2]["new"]["e"]<x[2]["old"]["e"]-.5 for x in S))
    print("LATE slices (old,new) ns:",*[[ (x[0],round(o)) for x in R for o in x[2][nm].get("offs",[]) if o>2.5][:40] for nm in ("old","new")], "slices",sum(x[1]["N"] for x in R))
    print("WORSE with new:")
    for x in sorted(R,key=lambda x:x[2]["old"]["e"]-x[2]["new"]["e"])[:8]:
        if x[2]["new"]["e"]>x[2]["old"]["e"]+.05: print(json.dumps(x)[:900])
    print("WORST new:")
    for x in sorted(R,key=lambda x:-x[2]["new"]["e"])[:6]: print(json.dumps((x[0],x[1],x[2]["new"]))[:600], "OLD %.3g"%x[2]["old"]["e"])
