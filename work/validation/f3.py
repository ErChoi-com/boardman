from quick import *
import time
from f1 import F,BASE,T,R,nc
from kicad_mcp.design_check import check_board
def one(text,add={},skip=('drawing','pcb','copper')):
    t0=time.time(); sch,d=from_net(text)
    it=dict(d.get('intent') or {}); it.update(T.INTENT_ADD); it.update(add); (Path(sch).parent/'intent.json').write_text(json.dumps(it))
    t1=time.time(); c=check_board(sch,skip=list(skip))
    return {'sch':sch,'passed':c['passed'],'f':sorted(c['failures']),'w':sorted(f'{n}: {w}' for n,s in c['sections'].items() for w in s['warnings']),'t':[round(t1-t0),round(time.time()-t1)]}
def loop(F,base_text=BASE,base_add={}):
    base=one(base_text,base_add); print('BASE',json.dumps(base,indent=0,ensure_ascii=False)[:2500],flush=True)
    for n,(f,add) in F.items():
        if n.startswith('0') or (len(sys.argv)>1 and n.split()[0] not in sys.argv[1:]): continue
        try: r=one(f(base_text),{**base_add,**add})
        except Exception as e: print('=====',n,'EXC',type(e).__name__,str(e)[:500],flush=True); continue
        print('=====',n,'passed',r['passed'],r['t'])
        for k in 'fw':
            for x in r[k]:
                if x not in base[k]: print('  +'+k,x[:300])
            for x in base[k]:
                if x not in r[k]: print('  -'+k,x[:110])
        sys.stdout.flush()
if __name__=='__main__': loop(F)
