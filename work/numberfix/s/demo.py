import sys, tempfile, pathlib, glob, shutil, traceback, time
from kicad_mcp import check_voltages as CV, design_check as D, bus_checks as BC
shutil.copytree('/usr/share/kicad/demos','/tmp/demos',dirs_exist_ok=True)
pros=[p for p in sorted(glob.glob('/tmp/demos/**/*.kicad_pro',recursive=True))+sorted(glob.glob('/repo/examples/**/*.kicad_pro',recursive=True)) if pathlib.Path(p).with_suffix('.kicad_sch').exists()]
print(len(pros),"projects")
for p in pros:
    s=str(pathlib.Path(p).with_suffix('.kicad_sch')); t=time.time()
    try:
        w=pathlib.Path(tempfile.mkdtemp()); parts,knets=CV._kicad_netlist(s,w)
        bad,marked=CV.open_supplies(s,parts,knets)
        it=D.load_intent({},s); b=D._Board(s,it); f=[];n=[]
        BC.i2c_order(b,f,n,D._corners,D._finding); D._regulators(b,f,n)
        print('##',pathlib.Path(p).stem,len(parts),'open',len(bad),'marked',len(marked),'i2c ok',sum(x['ok'] for x in f if x['check']=='i2c_order'),'%.1fs'%(time.time()-t),flush=True)
        for x in bad[:12]: print('   OPEN',x['pin'],parts[x['part']]['lib'],x['why'][:90])
        for x in marked[:6]: print('   marked',x['pin'],parts[x['part']]['lib'],x['why'][-60:])
        for x in f:
            if not x['ok'] or x['check']=='regulator_output': print('   ',x['ok'],x['check'],x['formula'][:150],x['value'])
        for x in n:
            if x['check'] in('i2c_order','regulator_output'): print('   need',x['part'],x['why'][:150])
    except Exception as e: print('##',p,'EXC',type(e).__name__,str(e)[:200],flush=True)
