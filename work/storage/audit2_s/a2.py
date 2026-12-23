from com import *
from kicad_mcp import sexpr as SX, _libedit as LE, rules as RL, pcb_extra as PX, routing as RT, symbol_editor as SE
def _locked(ops):
    d=new('a'); s,b=files(d); pro=b.with_suffix('.kicad_pro')
    board.add_text(str(b),'x',5,5)
    d2=Path(tempfile.mkdtemp())/'z'; shutil.copytree(d,d2)
    b=d2/b.name; (d2/f'~{pro.name}.lck').write_text('{"hostname": "other", "username": "other"}')
    return b
def t1_locked_project():
    out={}
    fns={'text':lambda b:board.add_text(b,'q',5,5),'outline':lambda b:board.set_board_outline(b,40,30),
     'thickness':lambda b:PX.set_board_thickness(b,1.0),'layers':lambda b:RT.set_copper_layers(b,4),
     'track':lambda b:RT.add_track(b,[[5,5],[10,5]],net='N1') ,'via':lambda b:RT.add_via(b,10,10,net='N2'),
     'origin':lambda b:PX.set_board_origin(b,5,5),'place':lambda b:board.place_footprint(b,"Resistor_SMD:R_0805_2012Metric","R1","1k",10,10),
     'zone':lambda b:RT.add_zone(b,net='GND',layer='B.Cu',fill=False),'keepout':lambda b:PX.add_keepout(b,points=[[1,1],[5,1],[5,5]]),
     'holes':lambda b:board.add_mounting_holes(b)}
    for n,f in fns.items():
        b=str(_locked(0))
        try: f(b); out[n]='ok'
        except Exception as e: out[n]=type(e).__name__+' '+str(e)[:110]
    return json.dumps(out,indent=1)
def t2_leak_single_tool():
    d=new('b'); s,b=files(d); board.add_text(str(b),'x',5,5)
    try: app._ALL['set_design_rules'][0](str(b),min_track_width_mm=0.77,min_clearance_mm=1e9); e='no error'
    except Exception as x: e=str(x)[:80]
    board.add_text(str(b),'y',5,5)
    return e,'| leaked into .kicad_pro by next save:', '0.77' in b.with_suffix('.kicad_pro').read_text()
def _rb(fail_from,exc=OSError(28,'No space')):
    d=new('c'); s,b=files(d); a=snap(d); real=os.replace; n=[0]
    def rep(x,y):
        n[0]+=1
        if n[0]>=fail_from: raise exc
        real(x,y)
    ops=[{"op":"sheet","name":"S"},{"op":"place","lib_id":"No:No","at":[1,1]}]
    os.replace=rep
    try: batch.sch_apply(str(s),ops,verify=False); e='OK?'
    except BaseException as x: e=type(x).__name__+': '+str(x)
    finally: os.replace=real
    return e[:260],diff(a,snap(d)),'open tx left:',len(storage._OPEN)
def t3_restore_fails(): return _rb(3)
def t4_kbd_in_restore(): return _rb(3,KeyboardInterrupt())
def t5_kbd():
    d=new('e'); s,b=files(d); board.add_text(str(b),'x',5,5); a=snap(d)
    def k(**kw): raise KeyboardInterrupt
    batch._OPS['kbd']=(k,{}); batch._PCB_OPS['kbd']=k
    try: batch.sch_apply(str(s),[{"op":"sheet","name":"S"},{"op":"kbd"}],verify=False)
    except KeyboardInterrupt: pass
    r1=diff(a,snap(d))
    try: batch.pcb_apply(str(b),[{"op":"net_class","name":"LEAK","track_width_mm":0.7},{"op":"kbd"}])
    except KeyboardInterrupt: pass
    board.add_text(str(b),'y',5,5)
    return r1,'leak',b'LEAK' in snap(d)['e.kicad_pro'],len(storage._OPEN),app._BATCH
def t6_libcache():
    d=new('f'); s,b=files(d); lib=d/'l.kicad_sym'
    lib.write_text("(kicad_symbol_lib\n\t(version 20241209)\n\t"+schematic._resolve_symbol("Device:R",None).replace("Device:R","R")+"\n)\n")
    (d/'sym-lib-table').write_text('(sym_lib_table\n  (version 7)\n  (lib (name "l")(type "KiCad")(uri "${KIPRJMOD}/l.kicad_sym")(options "")(descr ""))\n)\n')
    a=snap(d)
    try:
        with storage.transaction():
            SE.sym_add_pin(str(lib),'R','GHOSTPIN'); schematic.add_symbol(str(s),'l:R',50,50); 1/0
    except ZeroDivisionError: pass
    r=diff(a,snap(d))
    schematic.add_symbol(str(s),'l:R',50,50)
    return r,'rolled-back pin embedded in later placed symbol:','GHOSTPIN' in s.read_text()
def _nonroot(fn):
    r,w=os.pipe(); pid=os.fork()
    if pid==0:
        os.setgid(1234); os.setuid(1234)
        try: x='OK '+str(fn())[:60]
        except BaseException as e: x=type(e).__name__+': '+str(e)
        os.write(w,x.encode()); os._exit(0)
    os.waitpid(pid,0); return os.read(r,2000).decode()
def t7_rodir():
    d=Path('/tmp/zz/g'); d.mkdir(parents=True); project.create_project(str(d),'g'); s,b=files(d)
    os.chmod('/tmp/zz',0o755);os.chmod(d,0o755)
    for p in d.iterdir(): os.chmod(p,0o666)
    return _nonroot(lambda: schematic.add_symbol(str(s),"Device:R",50,50))
def t8_symlinkdir_leak():
    d=new('h'); s,b=files(d); l=d.parent/'link'; l.symlink_to(d); b2=l/b.name
    board.add_text(str(b),'x',5,5); app.load(str(b2)); a=snap(d)
    app.forget(); app.load(str(b2))
    try: batch.pcb_apply(str(b),[{"op":"net_class","name":"LEAK","track_width_mm":0.7},{"op":"move","ref":"NO","x_mm":1,"y_mm":1}])
    except RuntimeError: pass
    for q in (b,b2):
        app.forget(); board.add_text(str(q),'y',5,5)
    return 'leak',b'LEAK' in snap(d)['h.kicad_pro']
def t9_demo():
    out={}
    for root in list(Path('/usr/share/kicad/demos').glob('*/*.kicad_pro'))[:40]:
        if root.parent.name not in ('complex_hierarchy','multichannel','video','pic_programmer','ecc83','flat_hierarchy'): continue
        d=Path(tempfile.mkdtemp())/'p'; shutil.copytree(root.parent,d)
        s=d/(root.stem+'.kicad_sch'); b=d/(root.stem+'.kicad_pcb'); a=snap(d); t=time.time(); r=[]
        try:
            batch.sch_apply(str(s),[{"op":"sheet","name":"NewS"},{"op":"place","lib_id":"Device:R","at":[50,50]}],dry_run=True); r.append(diff(a,snap(d)))
        except Exception as e: r+=['EXC '+str(e)[:150],diff(a,snap(d))]
        if b.exists():
            try: batch.pcb_apply(str(b),[{"op":"net_class","name":"LEAK","track_width_mm":0.7},{"op":"text","text":"zz","x_mm":5,"y_mm":5},{"op":"move","ref":"NO","x_mm":1,"y_mm":1}])
            except Exception as e: pass
            r.append(diff(a,snap(d)))
            try: board.add_text(str(b),'y',5,5); r.append('save ok')
            except Exception as e: r.append('SAVE EXC '+str(e)[:200])
        out[root.stem]=(r,round(time.time()-t,1)); print('  ',root.stem,out[root.stem],flush=True)
    return len(out)
go(globals())
