from com import *
from kicad_mcp import rules as RL
BAD=[{"op":"net_class","name":"New","track_width_mm":0.7,"clearance_mm":1e9}]
def refused(b,ops=BAD):
    try: batch.pcb_apply(str(b),ops); return 'NOT REFUSED'
    except BaseException as e: return type(e).__name__+': '+str(e)[-220:]
def tmpl(): return sorted(p.name for p in Path('/tmp').iterdir() if 'kicad_mcp' in p.name)
def t1_folder():
    d=new('a'); s,b=files(d); board.add_text(str(b),'x',5,5); a=snap(d); sm=pcbnew.GetSettingsManager()
    b4=(sm.Prj().GetProjectFullName(),os.environ.get('KIPRJMOD'))
    r=refused(b); app.load(str(b))
    return r[-60:],diff(a,snap(d)),tmpl(),b4,'after',(sm.Prj().GetProjectFullName(),os.environ.get('KIPRJMOD')),app.load(str(b)).GetProject().GetProjectFullName()
def t2_same_save():
    out=[]
    for fail in(0,1,2):
        d=new('q'); s,b=files(d); board.add_text(str(b),'x',5,5)
        if fail: refused(b)
        if fail==2: held=app.load(str(b)); refused(b); 
        RL.set_net_class(str(b),'HV',track_width_mm=0.5,patterns=['P*']); RL.set_design_rules(str(b),min_track_width_mm=0.15); board.add_text(str(b),'y',5,6)
        import re; out.append((json.loads(b.with_suffix('.kicad_pro').read_text()),re.sub(r'\(uuid "[^"]+"\)','',b.read_text()),b.with_suffix('.kicad_prl').read_text()))
    return [out[0][i]==o[i] for o in out[1:] for i in range(3)]
def t3_locked():
    d=new('c'); s,b=files(d); board.add_text(str(b),'x',5,5); d2=Path(tempfile.mkdtemp())/'z'; shutil.copytree(d,d2); b=d2/b.name
    (d2/'~c.kicad_pro.lck').write_text('{"hostname": "other", "username": "other"}'); a=snap(d2)
    r=[refused(b)[-150:],refused(b,[{"op":"text","text":"q","x_mm":1,"y_mm":1},{"op":"move","ref":"NO","x_mm":1,"y_mm":1}])[-150:]]
    r.append(diff(a,snap(d2)));  board.add_text(str(b),'later',5,5); return r,diff(a,snap(d2)),RL.list_net_classes(str(b))['classes'][0]['track_width_mm'],len(RL.list_net_classes(str(b))['classes'])
def t4_tmpfull():
    d=new('e'); s,b=files(d); board.add_text(str(b),'x',5,5); a=snap(d)
    old=resource.getrlimit(resource.RLIMIT_FSIZE); signal.signal(signal.SIGXFSZ,signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE,(200,old[1]))
    r=refused(b); resource.setrlimit(resource.RLIMIT_FSIZE,old)
    r2=diff(a,snap(d)); board.add_text(str(b),'y',5,5); return r,r2,'leak','New' in b.with_suffix('.kicad_pro').read_text()
def t5_notmp():
    d=new('f'); s,b=files(d); board.add_text(str(b),'x',5,5); a=snap(d); t=tempfile.tempdir; app.load(str(b))
    tempfile.tempdir='/nonexistent'; r=refused(b); tempfile.tempdir=t
    r2=diff(a,snap(d)); board.add_text(str(b),'y',5,5); return r,r2,'leak','New' in b.with_suffix('.kicad_pro').read_text(),len(storage._OPEN)
def t6_two_boards():
    d=new('g'); s,b=files(d); e=new('h'); s2,b2=files(e); board.add_text(str(b),'x',5,5); board.add_text(str(b2),'x',5,5)
    RL.set_net_class(str(b2),'KEEP',track_width_mm=.4)
    try:
        with storage.transaction(): RL.set_net_class(str(b),'L1',track_width_mm=.4); RL.set_net_class(str(b2),'L2',track_width_mm=.4); 1/0
    except ZeroDivisionError: pass
    n=[[c['name'] for c in RL.list_net_classes(str(x))['classes']] for x in(b,b2)]; board.add_text(str(b),'y',5,5); board.add_text(str(b2),'y',5,5)
    return n,[k in p.with_suffix('.kicad_pro').read_text() for p in(b,b2) for k in('L1','L2','KEEP')]
def t7_ro_pro():
    d=new('i'); s,b=files(d); board.add_text(str(b),'x',5,5); e=Path(tempfile.mkdtemp())/'i'; shutil.copytree(d,e); b=e/b.name
    os.chmod(e.parent,0o755)
    for p in [e,*e.iterdir()]: os.chown(p,1234,1234)
    os.chmod(e/'i.kicad_pro',0o444); r,w=os.pipe(); pid=os.fork()
    if not pid:
        os.setgid(1234); os.setuid(1234); os.environ['HOME']='/tmp/h2'
        x=[refused(b)]
        try: board.add_text(str(b),'later',5,5); x.append('later ok')
        except BaseException as q: x.append(str(q)[:200])
        os.write(w,json.dumps(x).encode()); os._exit(0)
    os.waitpid(pid,0); return os.read(r,3000).decode()
def t8_textvar():
    d=new('j'); s,b=files(d); board.add_text(str(b),'x',5,5); pro=b.with_suffix('.kicad_pro'); app.forget(); app.drop_boards([str(b)])
    j=json.loads(pro.read_text()); j['text_variables']={'REV':'7'}; pro.write_text(json.dumps(j)); board.add_text(str(b),'${REV}',5,5)
    f=lambda: [x.GetShownText(True) for x in app.load(str(b)).GetDrawings()]
    a=f(); refused(b); return a,f(), json.loads(pro.read_text())['text_variables']
go(globals())
print('left in tmp',tmpl())
