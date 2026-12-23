import sys,time,threading,json; sys.path.insert(0,"/tmp/claude-0/s/593797101788/scratchpad/stress")
import files as X
from pathlib import Path
T=X.T; F=X.F
def go(chip,pins=None,seconds=1.0,out="o",inputs=None):
    sch,p=T._board(chip); t=time.time()
    r=F.run_firmware(sch,T._elf(chip),pins or p,seconds=seconds,out_dir=str(X.O/out),inputs=inputs)
    on=[e["t"] for e in r["leds"] if e["led"]=="D1"]; per=(on[-1]-on[0])/(len(on)-1) if len(on)>1 else None
    return per,r,time.time()-t
for chip in T.CHIPS:
    sch,p=T._board(chip); d=json.loads(Path(p).read_text())
    for hz in (d["sysclk_hz"],d["sysclk_hz"]//2,None):
        q=X.O/"p.json"; e=dict(d); e.pop("sysclk_hz"); 
        if hz: e["sysclk_hz"]=hz
        q.write_text(json.dumps(e))
        try:
            per,r,_=go(chip,str(q),0.5); print("CLOCK",chip,hz,"LED every",per,"errors",r["errors"],"| said:",[n[:260] for n in r["not_modelled"] if "lock" in n or "baud" in n or "MHz" in n])
        except Exception as x: print("CLOCK",chip,hz,"RAISED",str(x)[:300])
    res={}
    def th(i): 
        u=T.CHIPS[chip][3]
        try: res[i]=go(chip,None,0.5,f"par{i}",[{"at":0.1,"uart":u,"text":"AB"[i]}])
        except Exception as x: res[i]=x
    ts=[threading.Thread(target=th,args=(i,)) for i in range(2)]; [t.start() for t in ts]; [t.join() for t in ts]
    print("TWO",chip,[(v[0],v[1]["uart"],v[1]["errors"]) if isinstance(v,tuple) else repr(v)[:300] for v in (res[0],res[1])])
    u=T.CHIPS[chip][3]; per,r,w=go(chip,None,60.0,"long",[{"at":59.9,"uart":u,"text":"n"}])
    print("LONG",chip,"60 s took %.0f s"%w,per,len(r["leds"]),r["uart"],r["errors"],r["ran_seconds"],flush=True)
