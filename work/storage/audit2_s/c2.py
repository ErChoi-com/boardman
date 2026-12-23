from com import *
from kicad_mcp import rules as RL, sexpr as SX
import ctypes; C=ctypes.CDLL(None); C.getenv.restype=ctypes.c_char_p
OK=[{"op":"net_class","name":"LEAK","track_width_mm":0.7},{"op":"rules","min_track_width_mm":0.777},{"op":"move","ref":"NO","x_mm":1,"y_mm":1}]
def refused(b,ops=OK):
    try: batch.pcb_apply(str(b),ops); return 'NOT REFUSED'
    except BaseException as e: return type(e).__name__+': '+str(e)[-300:]
def leak(b): t=b.with_suffix('.kicad_pro').read_text(); return 'LEAK' in t or '0.777' in t
def t1_env():
    d=new('a'); s,b=files(d); board.add_text(str(b),'x',5,5); x=C.getenv(b'KIPRJMOD'); refused(b); y=C.getenv(b'KIPRJMOD'); board.add_text(str(b),'x',5,5); return x,y,C.getenv(b'KIPRJMOD')
def t2_notmp_leak():
    d=new('f'); s,b=files(d); board.add_text(str(b),'x',5,5); a=snap(d); app.load(str(b))
    tempfile.tempdir='/nonexistent'; r=refused(b); tempfile.tempdir=None
    r2=diff(a,snap(d)); board.add_text(str(b),'y',5,5); return r,r2,'LEAKED',leak(b)
def t3_full_leak():
    # one real full /tmp-like disk for TMPDIR
    d=new('g'); s,b=files(d); board.add_text(str(b),'x',5,5); a=snap(d); app.load(str(b))
    tempfile.tempdir='/small'; 
    with open('/small/fill','wb',0) as f:
        try:
            while True: f.write(b'x'*4096)
        except OSError: pass
    r=refused(b); os.unlink('/small/fill'); left=os.listdir('/small'); tempfile.tempdir=None
    r2=diff(a,snap(d)); board.add_text(str(b),'y',5,5); return r,r2,'LEAKED',leak(b),left
def t4_projdisk_full():
    out={}
    for what in('sch','pcb','child','inplace'):
        d=Path('/small')/what; d.mkdir(); project.create_project(str(d),'p'); s,b=files(d)
        for i in range(4): schematic.add_symbol(str(s),"Device:R",50+i*10,50); board.add_text(str(b),'x%d'%i,5,5)
        a=snap(d); f=open('/small/fill','wb',0)
        try:
            while True: f.write(b'x'*4096)
        except OSError: pass
        try:
            if what=='sch': r=schematic.add_symbol(str(s),"Device:C",20,90)
            if what=='pcb': r=RL.set_net_class(str(b),'LEAK',track_width_mm=.6)
            if what=='child': r=batch.sch_apply(str(s),[{"op":"sheet","name":"S"}],verify=False)
            if what=='inplace': r='n/a'
        except Exception as e: r=type(e).__name__+' '+str(e)[:110]
        f.close(); os.unlink('/small/fill'); out[what]=(str(r)[:140],diff(a,snap(d)))
        shutil.rmtree(d)
    return json.dumps(out,indent=1)
def t5_symlinked_board():
    d=new('h'); s,b=files(d); board.add_text(str(b),'x',5,5); st=d/'store'; st.mkdir(); real=st/'real.kicad_pcb'; b.rename(real); b.symlink_to(real)
    app.forget(); c0=real.read_bytes()
    board.add_text(str(b),'ONE',5,5); r=['after save: link?',b.is_symlink(),'target has edit',b'ONE' in real.read_bytes(),'via link',b'ONE' in b.read_bytes()]
    if not b.is_symlink(): b.unlink(); real.write_bytes(c0); b.symlink_to(real); app.forget()
    try:
        with storage.transaction(): board.add_text(str(b),'TWO',5,5); 1/0
    except ZeroDivisionError as e: r.append('rolled back')
    except Exception as e: r.append(str(e)[:200])
    return r,'link?',b.is_symlink(),'TWO still there',b'TWO' in b.read_bytes()
def t6_dir_link():
    d=new('k'); l=d.parent/'ln'; l.symlink_to(d); s=l/'k.kicad_sch'; a=snap(d)
    try: batch.sch_apply(str(s),[{"op":"sheet","name":"S"},{"op":"place","lib_id":"No:No","at":[1,1]}],verify=False)
    except RuntimeError: pass
    return diff(a,snap(d))
def t7_users():
    out={}
    def case(n,first,edit,dry,bad=True):
        d=new('u'); s,b=files(d); hierarchy.add_sheet(str(s),'C',file='c.kicad_sch'); c=d/'c.kicad_sch'
        if first: schematic.add_symbol(str(s),"Device:R",80,80)
        a=snap(d); batch._OPS['ue']=(lambda schematic_path: edit(s,c,d) or {},{})
        ops=[{"op":"place","lib_id":"Device:R","at":[50,50]},{"op":"sheet","name":"N"},{"op":"ue"},{"op":"place","lib_id":"Device:R","at":[90,50]}]+([{"op":"place","lib_id":"No:No","at":[1,1]}] if not dry else [])
        try: r=str(batch.sch_apply(str(s),ops,dry_run=dry,verify=False).get('dry_run'))
        except Exception as e: r=type(e).__name__+' '+str(e)
        df=diff(a,snap(d)); bk=[x for x in __import__('re').findall(r'original is in ([^)]+)\)',r)]
        out[n]={'msg':r[-330:],'diff':df,'user text kept':[('USERMARK' in p.read_text()) for p in (s,c,d/'N.kicad_sch') if p.exists()],'backup ok':[Path(x).read_bytes()==a['u.kicad_sch'] for x in bk]}
    mark=lambda p: p.write_text(p.read_text().replace('(paper "A4")','(paper "A3")\n\t(title_block (title "USERMARK"))'))
    case('same file, fail',0,lambda s,c,d:mark(s),False)
    case('same file, dry',0,lambda s,c,d:mark(s),True)
    case('new child edited by user',0,lambda s,c,d:mark(d/'N.kicad_sch'),True)
    case('untouched child edited',0,lambda s,c,d:mark(c),False)
    case('user deleted new child',0,lambda s,c,d:(d/'N.kicad_sch').unlink(),False)
    case('user deleted child, untouched',0,lambda s,c,d:c.unlink(),False)
    def swap(s,c,d): t=s.with_suffix('.t'); t.write_text(s.read_text()); mark(t); os.replace(t,s)
    case('user atomic replace',0,swap,False)
    return json.dumps(out,indent=1)
go(globals())
