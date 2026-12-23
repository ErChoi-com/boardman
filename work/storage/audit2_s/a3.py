from com import *
from kicad_mcp import rules as RL
def t1_prl():
    out={}
    for how in ('dry','fail-verify-n/a','old-prl'):
        d=new('a'); s,b=files(d); prl=d/'a.kicad_prl'
        if how=='old-prl': prl.write_text('{"meta":{"filename":"a.kicad_prl","version":3},"board":{"active_layer":3}}')
        else: prl.unlink(missing_ok=True)
        a=snap(d); batch.sch_apply(str(s),[{"op":"place","lib_id":"Device:R","at":[50,50]}],dry_run=True); out[how]=diff(a,snap(d))
    return out
def t2_leak_netclass_tool():
    d=new('b'); s,b=files(d); board.add_text(str(b),'x',5,5)
    try: app._ALL['set_net_class'][0](str(b),'Default',track_width_mm=0.777,clearance_mm=1e9); e='no error'
    except Exception as x: e=str(x)[:80]
    board.add_text(str(b),'y',5,5)
    return e,'| refused width in .kicad_pro after next save:', '0.777' in b.with_suffix('.kicad_pro').read_text()
def t3_schema():
    import hashlib,asyncio
    from kicad_mcp.app import mcp
    L=asyncio.run(mcp.list_tools()); 
    for t in L: 
        if t.name in('sch_apply','pcb_apply','add_sheet','sch','sheet'): print('  ',t.name,hashlib.md5(json.dumps(t.model_dump(exclude={'description'}),sort_keys=True,default=str).encode()).hexdigest()[:8])
    from mcp.server.fastmcp.tools import Tool
    al={n:json.dumps(Tool.from_function(v[0],name=n).parameters,sort_keys=True)+str(Tool.from_function(v[0],name=n).description) for n,v in app._ALL.items()}
    h={n:hashlib.md5(x.encode()).hexdigest()[:8] for n,x in al.items()}
    return len(L),len(h),hashlib.md5(json.dumps(sorted(h.items())).encode()).hexdigest(),{n:h[n] for n in('add_sheet','add_sheet_pin','remove_sheet','sch_apply','pcb_apply')}
def _nonroot(fn):
    r,w=os.pipe(); pid=os.fork()
    if pid==0:
        os.setgid(1234); os.setuid(1234)
        try: x='OK '+str(fn())[:60]
        except BaseException as e: x=type(e).__name__+': '+str(e)
        os.write(w,x.encode()); os._exit(0)
    os.waitpid(pid,0); return os.read(r,2000).decode()
def t4_rodir():
    d=Path('/tmp/zz/g'); d.mkdir(parents=True); project.create_project(str(d),'g'); s,b=files(d)
    os.chmod('/tmp/zz',0o755);os.chmod(d,0o755)
    for p in d.iterdir(): os.chmod(p,0o666)
    return _nonroot(lambda: schematic.add_symbol(str(s),"Device:R",50,50))
def t5_hardlink():
    d=new('h'); s,b=files(d); os.link(s,d/'hl'); schematic.add_symbol(str(s),"Device:R",50,50); return 'hardlink still same',(d/'hl').samefile(s)
def t6_time():
    d=new('i'); s,b=files(d); board.add_text(str(b),'x',5,5); t=time.time()
    for i in range(40): board.add_text(str(b),'x',5,5)
    return 'ms per save',round((time.time()-t)*25,1)
def t7_panel_save_false():
    import kicad_mcp.panelize as PN
    d=new('j'); s,b=files(d); board.set_board_outline(str(b),20,20) if 0 else board.set_board_outline(str(b),width_mm=20,height_mm=20)
    out=d/'panel.kicad_pcb'; real=pcbnew.SaveBoard
    PN.pcbnew.SaveBoard=lambda p,bd,*a: False if 'panel' in str(p) else real(p,bd,*a)
    try: 
        fn=[f for n,f in vars(PN).items() if n.startswith('panel') and callable(f) and f.__module__==PN.__name__][0]
        return fn.__name__,str(fn(str(b),rows=1,cols=2,out_path=str(out)) if 'out_path' in __import__('inspect').signature(fn).parameters else __import__('inspect').signature(fn))[:200],out.exists()
    finally: PN.pcbnew.SaveBoard=real
go(globals())
