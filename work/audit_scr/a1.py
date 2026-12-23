from com import *
from kicad_mcp import sexpr as SX, _libedit as LE, sch_tidy, rules as RL
def t1_parse_trailing():
    out={}
    for t in ['(a) b','(a) (b)','(a)(kicad_sch','','x','(a) "b','\ufeff(a)']:
        for n,f in(('parse',SX.parse),('check',SX.check)):
            try: out[t,n]=f(t)
            except Exception as e: out[t,n]='ERR '+str(e)[:40]
    return out
def t2_kill_midboard():
    d=new('a'); s,b=files(d)
    for i in range(60): 
        bd=app.load(str(b)); t=pcbnew.PCB_TEXT(bd); t.SetText('t%d'%i); bd.Add(t)
    app.save(bd,str(b)); n0=b.stat().st_size
    st=lim(lambda: board.add_text(str(b),'more',5,5),n0//2,signal.SIG_DFL)
    app.forget()
    try: pcbnew.LoadBoard(str(b)); ok='loads'
    except Exception as e: ok='BROKEN '+str(e)[:80]
    return 'status',st,n0,'->',b.stat().st_size,ok, sorted(p.name for p in b.parent.iterdir())
def t3_kill_midsch():
    d=new('b'); s,b=files(d)
    for i in range(3): schematic.add_symbol(str(s),"Device:R",50+i*10,50)
    a=snap(d)
    st=lim(lambda: schematic.add_symbol(str(s),"Device:C",20,90),3000,signal.SIG_DFL)
    return st,diff(a,snap(d)),[p.name for p in s.parent.iterdir()]
def _user(how):
    d=new('c'); s,b=files(d)
    c=s.parent/'other.kicad_sch'
    hierarchy.add_sheet(str(s),'O',file='other.kicad_sch')
    orig=batch._OPS['add_label']
    def ed(schematic_path,**k):
        s.write_text(s.read_text().replace('(paper "A4")','(paper "A3")'))
        return {}
    batch._OPS['useredit']=(ed,{})
    ops=[{"op":"place","lib_id":"Device:R","at":[50,50]},{"op":"useredit"}]
    if how=='fail': ops.append({"op":"place","lib_id":"No:No","at":[1,1]})
    try: r=batch.sch_apply(str(s),ops,dry_run=how=='dry',verify=False).get('dry_run')
    except Exception as e: r=str(e)[-200:]
    return "user's A3 edit kept:", '"A3"' in s.read_text(), '| msg:',r
def t4_user_edit_fail(): return _user('fail')
def t5_user_edit_dry(): return _user('dry')
def t6_user_edit_recorded_only():
    d=new('e'); s,b=files(d); pro=b.with_suffix('.kicad_pro'); board.add_text(str(b),'x',5,5)
    try:
        with storage.transaction():
            board.add_text(str(b),'y',5,5)
            j=json.loads(pro.read_text()); j['text_variables']={'USER':'1'}; pro.write_text(json.dumps(j))
            raise ZeroDivisionError
    except ZeroDivisionError: pass
    return "user's .kicad_pro edit (file the tx never changed) kept:", 'USER' in pro.read_text()
def t7_crlf():
    d=new('f'); s,b=files(d); s.write_bytes(s.read_bytes().replace(b'\n',b'\r\n'))
    schematic.add_symbol(str(s),"Device:R",50,50); x=s.read_bytes()
    return 'CRLF schematic after edit: crlf',x.count(b'\r\n'),'lf',x.count(b'\n')
def t8_other_writers():
    d=new('g'); s,b=files(d); 
    RL.set_custom_rules(str(b),"\n".join('(rule "HV%d" (condition "A.NetClass == \'HV\'") (constraint clearance (min 1.5mm)))'%i for i in range(60)))
    f=b.with_suffix('.kicad_dru'); n0=f.stat().st_size
    lim(lambda:RL.set_custom_rules(str(b),'(rule "Z" (constraint clearance (min 1mm)))'),2000)
    return 'kicad_dru',n0,'->',f.stat().st_size
def t9_other_tx():
    d=new('h'); s,b=files(d); a=snap(d)
    try:
        with storage.transaction(): RL.set_custom_rules(str(b),'(rule "Z" (constraint clearance (min 1mm)))'); 1/0
    except ZeroDivisionError: pass
    return 'after rolled back transaction',diff(a,snap(d))
def ta(): pass
def t10_dirro():
    d=new('i'); s,b=files(d); os.setuid; 
    n='電'*75
    p=s.parent/(n+'.kicad_sch'); p.write_bytes(s.read_bytes())
    return schematic.add_symbol(str(p),"Device:R",50,50)
def t11_kfiles():
    n=bad=0; t=time.time(); big=0
    for r in ('/usr/share/kicad','/usr/share/doc/kicad'):
        for p in Path(r).rglob('*'):
            if p.suffix in storage._SEXPR or p.name in storage._TABLES:
                if p.suffix=='.kicad_mod' and hash(p.name)%12: continue
                if p.suffix=='.kicad_sym' and p.stat().st_size>6e6: continue
                n+=1
                try:
                    x=p.read_text(encoding='utf-8'); storage.check_syntax(p,x)
                    if p.suffix!='.kicad_dru' and len(x)<2e6: SX.parse(x)
                except Exception as e: bad+=1; print('  BAD',p,str(e)[:100])
                if time.time()-t>120: return 'time',n,bad
    return n,bad
go(globals())
