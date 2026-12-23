import sys,subprocess,time,json,traceback,collections
from pathlib import Path
sys.path.insert(0,sys.argv[1]); tag=sys.argv[2]
import kicad_mcp
from kicad_mcp import sch_project_more as M, schematic as SC, sexpr as S, hierarchy as H
def netlist(sch):
    out=Path('/tmp/n.net'); 
    subprocess.run(['kicad-cli','sch','export','netlist','-o',str(out),str(sch)],capture_output=True,timeout=600)
    return [{f"{S.first(d,'ref')[1]}.{S.first(d,'pin')[1]}" for d in S.find(n,'node')} for n in S.find(S.first(S.parse(out.read_text()),'nets'),'net')]
res={}
import shutil
if not Path('/tmp/demos').exists(): shutil.copytree('/usr/share/kicad/demos','/tmp/demos')
pros=sorted(Path('/tmp/demos').rglob('*.kicad_pro'))
for pro in pros:
    root=pro.with_suffix('.kicad_sch')
    if not root.exists(): continue
    try: nets=netlist(root)
    except Exception as e: print('NL',root,e); continue
    want={p:frozenset(n) for n in nets for p in n}
    files=[p for p in root.parent.rglob('*.kicad_sch')]
    for f in files:
        t=time.time()
        try:
            sch=M._sch(str(f)); 
            _,paths=H.instance_paths(sch.path)
            if len(paths)!=1: continue
            kw={'refs':M._kicad_refs(sch)} if hasattr(M,'_kicad_refs') else {}
            c=M._Conn(sch,by_name=True,**kw)
        except Exception as e: print('EXC',tag,f,type(e).__name__,e); continue
        g=collections.defaultdict(set)
        for p,node,pw in c.pins:
            if not pw: g[c.find(node)].add(p['pin'])
        here={p for s in g.values() for p in s if p in want}
        over=under=0; ex=[]
        for s in g.values():
            s=s&here
            for p in s:
                w=want[p]&here
                if s-w: over+=1; ex.append(('over',p,sorted(s-w)[:3]))
                if w-s: under+=1; ex.append(('under',p,sorted(w-s)[:3]))
        try: n=M.list_unconnected_pins(str(f))['pins']; un=sorted(x['pin'] for x in n)
        except Exception as e: un='EXC '+str(e)[:80]
        res[str(f)]={'pins':len(here),'over':over,'under':under,'ex':ex[:6],'un':un,'missing':len({p for s in g.values() for p in s}-set(want)),'t':round(time.time()-t,2)}
json.dump(res,open(f'/o/conn_{tag}.json','w'),indent=0)
print(tag,len(res),sum(r['pins'] for r in res.values()),'over',sum(r['over'] for r in res.values()),'under',sum(r['under'] for r in res.values()),'t',sum(r['t'] for r in res.values()))
