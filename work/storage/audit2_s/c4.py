from com import *
from kicad_mcp import sexpr as SX, custom_parts as CP, pcb_more as PM, symbol_editor as SE
import random
CLI=str(app.KICAD_CLI)
def kc(*a):
    r=subprocess.run([CLI,*map(str,a)],capture_output=True,text=True); return r.returncode,(r.stdout+r.stderr)[-200:]
N=['a"b','c\\d','l1\nl2','é電😀','tab\tx','end\\','lit\\n','lit\\x41','"','\\"','cr\rx','Ω "q" \\ z','{brace}','%s ${X}','(p) ;#','bell\x07']
def strs(t,h): return [x for x in SX.walk(t,h)]
def t1_q():
    import itertools; R=random.Random(1); al='"\\\nnrtx0147aAé電 \t()\r😀{}'; bad=0
    for _ in range(30000):
        s=''.join(R.choice(al) for _ in range(R.randrange(0,9))); 
        if SX.parse('(a '+SX.q(s)+')')[1]!=s or not (SX.check('(a '+SX.q(s)+')') is None): bad+=1
    return bad
def t2_sch():
    d=new('a'); s,b=files(d); bad=[]
    for i,n in enumerate(N):
        try: schematic.add_symbol(str(s),"Device:R",30+i*10,50,value=n)
        except Exception as e: bad.append(('value',n,str(e)[:80]))
        ref='R%d'%(i+1)
        for f in (lambda:schematic.set_symbol_field(str(s),ref,'Note',n),lambda:schematic.set_symbol_field(str(s),'R1','F'+n,'v'),lambda:schematic.add_label(str(s),n,30+i*10,100)):
            try: f()
            except Exception as e: bad.append((n,type(e).__name__,str(e)[:90]))
    try: hierarchy.add_sheet(str(s),'S"h\\eet é',100,150,file='c.kicad_sch')
    except Exception as e: bad.append(('sheet',str(e)[:90]))
    t0=SX.parse(s.read_text()); rc=kc('sch','upgrade','--force',s); t1=SX.parse(s.read_text())
    P=lambda t:sorted((y[0][1],p[1],p[2]) for sy in SX.find(t,'symbol') for y in [[SX.first(sy,'uuid')]] for p in SX.find(sy,'property'))
    L=lambda t:sorted(x[1] for x in SX.find(t,'label')); Sh=lambda t:[(p[1],p[2]) for x in SX.find(t,'sheet') for p in SX.find(x,'property')]
    dp=[(x,y) for x,y in zip(P(t0),P(t1)) if x!=y][:6]
    return rc,'refused',bad,'props same',P(t0)==P(t1),dp,'labels',L(t0)==L(t1),[(x,y) for x,y in zip(L(t0),L(t1)) if x!=y],'sheet',Sh(t0)==Sh(t1),Sh(t1),len(P(t0))
def t3_sheet_ops():
    d=new('b'); s,b=files(d); out=[]
    for n in N:
        try: hierarchy.add_sheet(str(s),n,file='k%d.kicad_sch'%len(out)); hierarchy.add_sheet_pin(str(s),n,'P'); ok=[x['name'] for x in hierarchy.sheet_blocks(s.read_text())]; r=n in ok; hierarchy.remove_sheet(str(s),n); out.append((n,r,n not in [x['name'] for x in hierarchy.sheet_blocks(s.read_text())]))
        except Exception as e: out.append((n,type(e).__name__,str(e)[:100]))
    return [o for o in out if o[1:]!=(True,True)] or 'all ok'
def t4_fp():
    d=new('c'); s,b=files(d); out=[]
    for i,n in enumerate(N):
        try: r=CP.create_footprint(str(d),'FP%d'%i,pads=[{'number':'1','x_mm':0.1234567,'y_mm':-100.012345,'w_mm':1,'h_mm':1},{'number':'2','x_mm':2.000001,'y_mm':0,'w_mm':1,'h_mm':1}],description=n,keywords=n)
        except Exception as e: out.append((n,type(e).__name__,str(e)[:120])); continue
        f=next(d.rglob('FP%d.kicad_mod'%i)); t0=SX.parse(f.read_text()); fp=pcbnew.FootprintLoad(str(f.parent),f.stem)
        if fp.GetLibDescription()!=SX.first(t0,'descr')[1] or SX.first(t0,'descr')[1]!=n: out.append((n,'descr',fp.GetLibDescription()))
        if [(p.GetPosition().x,p.GetPosition().y) for p in fp.Pads()]!=[(123457,-100012345),(2000001,0)]: out.append((n,[(p.GetPosition().x,p.GetPosition().y) for p in fp.Pads()]))
    return out or 'all ok'
def t5_textbox():
    d=new('e'); s,b=files(d); out=[]
    for n in N:
        try: PM.add_textbox(str(b),n,100.012345,50.000001,20.5,10)
        except Exception as e: out.append((n,type(e).__name__,str(e)[:140]))
    app.forget(); got=[x.GetText() for x in pcbnew.LoadBoard(str(b)).GetDrawings()]
    return 'refused',out,'missing',[n for n in N if n not in got],got if any(n not in got for n in N) else ''
def t6_symlib():
    d=new('f'); s,b=files(d); out=[]; ns=['A"B','C\\D','é電','x y','a{b}']
    lib=d/'l.kicad_sym'; body=schematic._resolve_symbol("Device:R",None)
    lib.write_text("(kicad_symbol_lib\n\t(version 20241209)\n\t(generator \"x\")\n\t"+"\n\t".join(body.replace('"Device:R"',SX.q(n)).replace('"R_',SX.q(n)[:-1]+'_') for n in ns)+"\n)\n",encoding='utf-8')
    (d/'sym-lib-table').write_text('(sym_lib_table\n  (version 7)\n  (lib (name "l")(type "KiCad")(uri "${KIPRJMOD}/l.kicad_sym")(options "")(descr ""))\n)\n')
    for i,n in enumerate(ns):
        for nm,f in (('edit',lambda:SE.sym_add_pin(str(lib),n,'9')),('place',lambda:schematic.add_symbol(str(s),'l:'+n,50+20*i,50))):
            try: f()
            except Exception as e: out.append((n,nm,type(e).__name__,str(e)[:100]))
    a=[x[1] for x in SX.find(SX.parse(lib.read_text()),'symbol')]; rc=kc('sym','upgrade','--force',lib); c=[x[1] for x in SX.find(SX.parse(lib.read_text()),'symbol')]
    r=kc('sch','upgrade','--force',s); return out,a,rc,sorted(a)==sorted(c),r,[x[1] for x in [SX.first(q,'lib_id') for q in SX.find(SX.parse(s.read_text()),'symbol')]]
def t7_demos():
    n=ch=0; bad=[]
    for p in Path('/usr/share/kicad/demos').rglob('*.kicad_sch'):
        if p.stat().st_size>7e5 or n>40: continue
        n+=1; t=Path(tempfile.mkdtemp())/p.name; shutil.copy(p,t); 
        try:
            sch=schematic.Sch(str(t)) ; sch.save(); 
            if t.read_bytes()!=p.read_bytes(): bad.append(p.name)
            x=p.read_text()
            import re
            for m in re.finditer(r'"((?:[^"\\]|\\.)*)"',x):
                if SX.q(SX.unq(m[1]))!=m[0]: ch+=1; bad.append(m[0][:60]) if len(bad)<8 else 0
        except Exception as e: bad.append((p.name,str(e)[:90]))
    return n,'strings not round-tripping',ch,bad
import subprocess
go(globals())
