import sys,os,json,tempfile,shutil,resource,signal
from pathlib import Path
sys.path.insert(0,'/repo')
import kicad_mcp.app as app
from kicad_mcp import project,batch,board,rules,schematic,hierarchy
import pcbnew
def new(n):
    d=Path(tempfile.mkdtemp())/n; d.mkdir()
    r=project.create_project(str(d),n) if hasattr(project,'create_project') else None
    return d,r
import inspect; print(inspect.signature(project.create_project))
def snap(d): return {p.relative_to(d).as_posix():p.read_bytes() for p in d.rglob('*') if p.is_file()}
def diff(a,b): return {'added':sorted(set(b)-set(a)),'removed':sorted(set(a)-set(b)),'changed':sorted(k for k in a.keys()&b.keys() if a[k]!=b[k])}
def files(d): return next(d.rglob('*.kicad_sch')),next(d.rglob('*.kicad_pcb'))
def T(name,f):
    try: print('##',name,'->',f())
    except BaseException as e: print('##',name,'EXC',type(e).__name__,str(e)[:300])
def t1():
    d,_=new('a'); s,_b=files(d); a=snap(d)
    try: batch.sch_apply(str(s),[{"op":"sheet","name":"Sub"},{"op":"place","lib_id":"Nope:Nope","at":[10,10]}],verify=False)
    except Exception as e: err=str(e)[:90]
    return err,diff(a,snap(d))
def t2():
    d,_=new('b'); s,_b=files(d); a=snap(d)
    batch.sch_apply(str(s),[{"op":"sheet","name":"Sub"}],dry_run=True,verify=False)
    return diff(a,snap(d))
def t2b():
    # reused child sheet: instance renumbering in the child
    d,_=new('b2'); s,_b=files(d)
    hierarchy.add_sheet(str(s),"A",file="c.kicad_sch"); c=s.parent/'c.kicad_sch'
    schematic.add_symbol(schematic_path=str(c),lib_id="Device:R",x_mm=50,y_mm=50)
    a=snap(d)
    batch.sch_apply(str(s),[{"op":"sheet","name":"B","file":"c.kicad_sch","at":[120,50]}],dry_run=True,verify=False)
    return diff(a,snap(d))
def t3():
    d,_=new('c'); _s,b=files(d); a=snap(d)
    try: batch.pcb_apply(str(b),[{"op":"net_class","name":"LEAK","track_width_mm":0.7},{"op":"move","ref":"NOPE","x_mm":1,"y_mm":1}])
    except Exception as e: err=str(e)[:120]
    d1=diff(a,snap(d))
    board.add_text(str(b),"hi",5,5)
    pro=next(d.rglob('*.kicad_pro')).read_text()
    return err,'after failure:',d1,'| LEAK in project after a later unrelated edit:', 'LEAK' in pro
def t4():
    d,_=new('d'); _s,b=files(d); 
    bd=app.load(str(b))
    ro=d/'nodir'/'x.kicad_pcb'
    r=None
    try: r=pcbnew.SaveBoard(str(ro),bd)
    except Exception as e: r='raised '+type(e).__name__+str(e)[:100]
    return 'SaveBoard to missing dir returns',r
def lim(fn,target,n):
    pid=os.fork()
    if pid==0:
        signal.signal(signal.SIGXFSZ,signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE,(n,n))
        try: r=fn(); msg='RETURNED OK '+str(r)[:120]
        except BaseException as e: msg='raised '+type(e).__name__+': '+str(e)[:120]
        os.write(1,(msg+'\n').encode()); os._exit(0)
    os.waitpid(pid,0)
def t5():
    d,_=new('e'); s,_b=files(d)
    for i in range(6): schematic.add_symbol(schematic_path=str(s),lib_id="Device:R",x_mm=50+i*10,y_mm=50)
    n0=s.stat().st_size
    lim(lambda: schematic.add_symbol(schematic_path=str(s),lib_id="Device:C",x_mm=20,y_mm=90),s,4000)
    from kicad_mcp import sexpr as SX
    try: SX.parse(s.read_text()); ok='parses'
    except Exception as e: ok='BROKEN: '+str(e)[:60]
    return 'schematic size',n0,'->',s.stat().st_size,ok
def t6():
    d,_=new('f'); _s,b=files(d)
    for i in range(30): board.add_text(str(b),"text%d"%i,5+i,5)
    n0=b.stat().st_size
    lim(lambda: board.add_text(str(b),"more",50,50),b,2000)
    app.forget()
    try: ok=pcbnew.LoadBoard(str(b)) is not None
    except Exception as e: ok='BROKEN '+str(e)[:80]
    return 'board size',n0,'->',b.stat().st_size,'loads:',ok
for n,f in list(globals().items()):
    if n[0]=='t' and n[1:2].isdigit(): T(n,f)
