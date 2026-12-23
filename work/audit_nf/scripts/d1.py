import sys,glob,os,shutil,json,time
v=sys.argv[1]; sys.path.insert(0,'/a/'+v)
from kicad_mcp.design_check import check_design
from kicad_mcp.check_voltages import check_voltages
D='/tmp/d'; shutil.copytree('/usr/share/kicad/demos',D+'/demos',dirs_exist_ok=True); shutil.copytree('/a/'+v+'/examples',D+'/ex',dirs_exist_ok=True)
P=[p for p in sorted(glob.glob(D+'/**/*.kicad_pro',recursive=True)) if os.path.exists(p[:-3]+'sch')]
out={}
for p in P:
    t=time.time(); r={}
    ij=os.path.join(os.path.dirname(p),'intent.json'); it=json.load(open(ij)) if os.path.exists(ij) else {}
    for n,f in(('design',lambda s:check_design(s,it)),('volts',lambda s:check_voltages(s))):
        try:
            x=f(p[:-3]+'sch')
            r[n]=[x.get('status'),sorted(f"{q['check']}|{q['part']}|{q['formula']}" for q in x['findings'] if not q['ok']) if n=='design' else sorted(str((q['check'],q.get('part'),q.get('pin'),q.get('why','')[:120])) for q in x['violations']),
                  sorted(f"{q['check']}|{q['part']}|{q['why'][:140]}" for q in x['needs']) if n=='design' else sorted(str((q['check'],q.get('part'),q.get('pin'),q.get('why','')[:120])) for q in x['warnings'] if q['check']=='open_supply'),
                  sum(q['check']=='i2c_order' for q in x['findings']) if n=='design' else 0]
        except Exception as e: r[n]=['EXC '+type(e).__name__+str(e)[:150],[],[],0]
    out[p[7:]]=r; print(p[7:],round(time.time()-t),r['design'][0],r['volts'][0],flush=True)
    json.dump(out,open(f'/a/d1_{v}.json','w'))
print('END')
