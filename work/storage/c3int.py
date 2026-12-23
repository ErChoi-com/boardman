from com import *
from kicad_mcp import rules as RL
import random
def fill():
    f=open('/small/fill','wb',0)
    try:
        while True: f.write(b'x'*4096)
    except OSError: pass
    f.close()
def t1_lock_after_full():
    d=Path('/small/l'); d.mkdir(); project.create_project(str(d),'p'); s,b=files(d); board.add_text(str(b),'x',5,5); r=[]
    fill()
    for f in (lambda:RL.set_net_class(str(b),'A1',track_width_mm=.6),lambda:app._ALL['set_net_class'][0](str(b),'A2',track_width_mm=.6)):
        try: r.append(str(f())[:60])
        except Exception as e: r.append(str(e)[:80])
    os.unlink('/small/fill'); r.append(sorted(p.name for p in d.iterdir()))
    for f in (lambda:RL.set_net_class(str(b),'B',track_width_mm=.6),lambda:board.add_text(str(b),'y',5,5),lambda:RL.set_net_class(str(b),'B',track_width_mm=.6)):
        try: r.append('ok '+str(f())[:60])
        except Exception as e: r.append('ERR '+str(e)[:230])
    r.append(sorted(p.name for p in d.iterdir())); r.append(os.path.getsize(b)); shutil.rmtree(d); return json.dumps(r,indent=1)
def nonroot(fn,sig=None):
    r,w=os.pipe(); sys.stdout.flush(); pid=os.fork()
    if not pid:
        os.setgid(1234); os.setuid(1234); os.environ['HOME']='/tmp/h2'
        try: x='OK '+str(fn())[:300]
        except BaseException as e: x=type(e).__name__+': '+str(e)[:400]
        os.write(w,x.encode()); os._exit(0)
    st=os.waitpid(pid,0)[1]; os.close(w); return st,os.read(r,3000).decode()
def ro(n,small=False):
    d=(Path('/small') if small else Path(tempfile.mkdtemp()))/n; d.mkdir(); project.create_project(str(d),n); s,b=files(d)
    for i in range(3): schematic.add_symbol(str(s),"Device:R",50+i*10,50)
    os.chmod(d.parent,0o755)
    for p in d.iterdir(): os.chmod(p,0o666)
    os.chmod(d,0o555); return d,s,b
def t2_inplace():
    if not storage: return
    out={}
    d,s,b=ro('ra'); a=snap(d); out['ok']=nonroot(lambda:schematic.add_symbol(str(s),"Device:C",90,90)),diff(a,snap(d))
    a=snap(d); out['batch fail']=nonroot(lambda:batch.sch_apply(str(s),[{"op":"place","lib_id":"Device:C","at":[20,20]},{"op":"place","lib_id":"No:No","at":[1,1]}],verify=False)),diff(a,snap(d))
    def kill(): signal.signal(signal.SIGXFSZ,signal.SIG_DFL); resource.setrlimit(resource.RLIMIT_FSIZE,(len(a[s.name])+500,)*2); schematic.add_symbol(str(s),"Device:C",120,90)
    out['killed midway']=nonroot(kill),diff(a,snap(d)),len(a[s.name]),s.stat().st_size,storage.S and s.read_bytes()[-20:]
    d,s,b=ro('rb',True); a=snap(d); fill(); out['full disk']=nonroot(lambda:batch.sch_apply(str(s),[{"op":"place","lib_id":"Device:C","at":[20,20]},{"op":"place","lib_id":"Device:U" if 0 else "Device:Q_NPN_BCE","at":[60,90]},{"op":"place","lib_id":"MCU_ST_STM32F1:STM32F103C8Tx","at":[90,90]}],verify=False)),diff(a,snap(d)); os.unlink('/small/fill')
    d,s,b=ro('rc'); a=snap(d); out['board in ro folder']=nonroot(lambda:board.add_text(str(b),'x',5,5)),diff(a,snap(d))
    return json.dumps(out,indent=1,default=str)
def t3_sigint():
    if not storage: return
    from collections import Counter
    c=Counter(); bad=[]; R=random.Random(3); d=new('si'); s,b=files(d); hierarchy.add_sheet(str(s),'C',file='c.kicad_sch'); schematic.add_symbol(str(d/'c.kicad_sch'),"Device:R",50,50); board.add_text(str(b),'x',5,5)
    a=snap(d); und=set(os.listdir('/tmp'))
    def work(k):
        if k%2: batch.sch_apply(str(s),[{"op":"sheet","name":"N%d"%i,"file":"c.kicad_sch"} for i in range(3)]+[{"op":"place","lib_id":"No:No","at":[1,1]}],verify=False)
        else: batch.pcb_apply(str(b),[{"op":"net_class","name":"N","track_width_mm":.4},{"op":"text","text":"T","x_mm":1,"y_mm":1}]); 1/0
    schematic._lib_text(str(schematic._lib_file('Device',None)))
    for k in range(260):
        r,w=os.pipe(); pid=os.fork()
        if not pid:
            signal.signal(signal.SIGINT,signal.default_int_handler)
            def h(*_): signal.raise_signal(signal.SIGINT)
            signal.signal(signal.SIGALRM,h); T=.12 if k%2 else .05
            x='none'
            try:
                try:
                    signal.setitimer(signal.ITIMER_REAL,R.uniform(.0005,T),.003 if k%5==0 else 0)
                    if k%2: work(k)
                    else:
                        with storage.transaction(): work(k)
                finally: signal.setitimer(signal.ITIMER_REAL,0)
            except BaseException as e: x=type(e).__name__+('+note' if getattr(e,'__notes__',0) else '')
            os.write(w,json.dumps([x,len(storage._OPEN),str(app._BATCH['key'])]).encode()); os._exit(0)
        R.random(); st=os.waitpid(pid,0)[1]; os.close(w); m=os.read(r,900).decode(); os.close(r); df=diff(a,snap(d)); same=not any(df.values())
        c[('sch' if k%2 else 'pcb'),m,'same' if same else 'DIFF',st]+=1
        if not same: bad.append((k,m,df)); 
        if not same:
            for p in list(d.iterdir()): p.unlink()
            for n,x in a.items(): (d/n).write_bytes(x)
    for k,v in c.items(): print('  ',v,k)
    print('  bad',bad[:6]); return len(set(os.listdir('/tmp'))-und),'tmp dirs left',[ (x,os.listdir('/tmp/'+x)) for x in sorted(set(os.listdir('/tmp'))-und)][:4]
def t4_nested():
    if not storage: return
    d=new('ne'); s,b=files(d); f=d/'a.txt'; f.write_text('0'); out=[]
    import contextlib
    # inner undone, user edits, inner again, outer fails
    try:
        with storage.transaction():
            storage.write_text(f,'1')
            with contextlib.suppress(ZeroDivisionError):
                with storage.transaction(): storage.write_text(f,'2'); 1/0
            out.append(f.read_text()); f.write_text('USER')
            with contextlib.suppress(ZeroDivisionError):
                with storage.transaction(): storage.write_text(f,'3'); 1/0
            out.append(f.read_text()); 1/0
    except BaseException as e: out.append(type(e).__name__)
    out.append(f.read_text())
    # create+delete+recreate, rename over
    g=d/'g.txt'
    try:
        with storage.transaction():
            storage.write_text(g,'n')
            with storage.transaction(): storage.delete(g); storage.delete(f); 
            storage.write_text(f,'again'); 1/0
    except ZeroDivisionError: pass
    out+= [g.exists(),f.read_text()]
    # inner restore fails once, caller goes on, outer commits
    real=os.replace; n=[0]; sch0=s.read_bytes()
    def rep(x,y):
        n[0]+=1
        if n[0]==2: raise OSError(28,'No space')
        real(x,y)
    os.replace=rep
    try:
        with storage.transaction():
            try: batch.sch_apply(str(s),[{"op":"place","lib_id":"Device:R","at":[20,20]},{"op":"place","lib_id":"No:No","at":[1,1]}],verify=False)
            except RuntimeError as e: out.append(str(e)[-170:]); m=str(e)
    finally: os.replace=real
    import re; bk=Path(re.search(r'original is in ([^)]+)\)',m)[1]); out+=['orig kept after outer commit',bk.exists() and bk.read_bytes()==sch0]
    return json.dumps(out,indent=1)
def t5_bind():
    if not storage: return
    p='/bind/p.kicad_sch'; a=open(p,'rb').read()
    try: r=str(schematic.add_symbol(p,"Device:R",50,50))[:80]
    except Exception as e: r=type(e).__name__+' '+str(e)
    return r,'unchanged',a==open(p,'rb').read(),os.listdir('/bind')
def t6_crlf():
    d=new('cr'); s,b=files(d); s.write_bytes(s.read_bytes().replace(b'\n',b'\r\n')); out=[]
    schematic.add_symbol(str(s),"Device:R",50,50); hierarchy.add_sheet(str(s),'Q'); x=s.read_bytes(); out.append((x.count(b'\n'),x.count(b'\r\n'),x.count(b'\r\r')))
    schematic.set_symbol_field(str(s),'R1','Note','a\r\nb\nc'); x=s.read_bytes(); out.append((x.count(b'\n'),x.count(b'\r\n'),x.count(b'\r\r')))
    app._ALL
    from kicad_mcp import sch_tidy,sch_graphics_variants
    return out
go(globals())
