from com import *
exec(open('/scr/c4.py').read().split('def t1_q')[0].split('import *',1)[1])
import subprocess
from kicad_mcp import sexpr as SX
def one(n,how):
    d=new('a'); s,b=files(d); 
    if how=='value': schematic.add_symbol(str(s),"Device:R",50,50,value=n); get=lambda t:SX.find(SX.first(t,'symbol'),'property')[1][2]
    else: schematic.add_symbol(str(s),"Device:R",50,50)
    if how=='field': schematic.set_symbol_field(str(s),'R1','Note',n); get=lambda t:[p for p in SX.find(SX.first(t,'symbol'),'property') if p[1]=='Note'][0][2]
    if how=='fname': schematic.set_symbol_field(str(s),'R1','F'+n,'v'); get=lambda t:[p for p in SX.find(SX.first(t,'symbol'),'property') if p[2]=='v'][0][1][1:]
    if how=='label': schematic.add_label(str(s),n,100,100); get=lambda t:SX.first(t,'label')[1]
    if how=='sheet': hierarchy.add_sheet(str(s),n,100,150,file='c.kicad_sch'); get=lambda t:SX.find(SX.first(t,'sheet'),'property')[0][2]
    if how=='setval': schematic.set_symbol_field(str(s),'R1','Value',n); get=lambda t:SX.find(SX.first(t,'symbol'),'property')[1][2]
    if how=='fp': 
        schematic.set_symbol_field(str(s),'R1','Footprint',n); get=lambda t:SX.find(SX.first(t,'symbol'),'property')[2][2]
    g0=get(SX.parse(s.read_text())); rc=kc('sch','upgrade','--force',s); g1=get(SX.parse(s.read_text()))
    return None if rc[0]==0 and g0==n==g1 else ('KiCad rc',rc[0],'ours',g0,'after KiCad',g1)
for h in ('value','setval','field','fname','label','sheet'):
    for n in N:
        try: r=one(n,h)
        except Exception as e: r='refused: '+type(e).__name__+' '+str(e)[:130]
        if r: print(h,repr(n),r,flush=True)
for n in ('plain','A"B','C\\D','é電','x y','a{b}'):
    lib=Path(tempfile.mkdtemp())/'l.kicad_sym'; body=schematic._resolve_symbol("Device:R",None)
    lib.write_text("(kicad_symbol_lib\n\t(version 20241209)\n\t(generator \"x\")\n\t"+body.replace('"Device:R"',SX.q(n)).replace('"R_',SX.q(n)[:-1]+'_')+"\n)\n",encoding='utf-8'); print('lib',n,kc('sym','upgrade','--force',lib))
