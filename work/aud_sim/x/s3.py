import resource
exec(open("/w/x/s1.py").read().split("for n,s in CASES")[0])
CASES["wildread"]=U+'void main_(void){init();put(65);uint32_t s=0;for(uint32_t i=0;;i++){s+=R(0x40007800+0x10);if((i&0x3fff)==0)put(46);}}'   # CEC: polled, unmodelled, but goes on
CASES["f_nul"]=U+'void main_(void){init();put(65);((void(*)(void))0x90000001)();}'
n,sec=sys.argv[1],float(sys.argv[2])
e=arm(n,CASES[n]); t=time.time(); r=F.run_firmware(sch,e,P,seconds=sec); print("==",root,n,sec,round(time.time()-t,1),"s log MB",os.path.getsize(r["dir"]+"/renode.log")/1e6,"python peak MB",resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1e3); r["uart"]={k:(v[:20],len(v)) for k,v in r["uart"].items()}; show(r)
import shutil; shutil.rmtree(D)
