"""Writes a schematic straight from a netlist: symbols on a grid, a label / power symbol / no-connect on each pin."""
from h import *
import uuid,re
from h import _n
from kicad_mcp import sexpr as S
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project
from kicad_mcp.netlist_design import parse,check
U=lambda: str(uuid.uuid4())
_c={}
def lib(l):
    if l not in _c:
        t=SC._resolve_symbol(l,None); _c[l]=(t,SC._lib_pins(S.parse(t),1))
    return _c[l]
def write(sch,parts,fields,nets,nc,flags=()):
    """parts {ref:(lib,value,fp)}, nets {net:[ref.num]}, nc [ref.num]"""
    t=Path(sch).read_text(); root=re.search(r'\(uuid "?([0-9a-f-]+)',t).group(1); name=Path(sch).stem
    of={p:n for n,ps in nets.items() for p in ps}; libs={}; out=[]; k=0
    def sym(l,ref,val,x,y,fp='',f={}):
        libs[l]=lib(l)[0]
        f={**{q[1]:q[2] for q in S.find(S.parse(libs[l]),'property') if q[1] not in('Reference','Value','Footprint')},**f}
        fs=''.join(f'(property {S.q(a)} {S.q(b)} (at {x} {y} 0) (effects (font (size 1.27 1.27)) (hide yes)))' for a,b in f.items())
        pins=''.join(f'(pin {S.q(p["number"])} (uuid "{U()}"))' for p in lib(l)[1])
        out.append(f'(symbol (lib_id {S.q(l)}) (at {x} {y} 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (uuid "{U()}") (property "Reference" {S.q(ref)} (at {x} {y} 0) (effects (font (size 1.27 1.27)))) (property "Value" {S.q(val)} (at {x} {y} 0) (effects (font (size 1.27 1.27)))) (property "Footprint" {S.q(fp)} (at {x} {y} 0) (effects (font (size 1.27 1.27)) (hide yes))) {fs} {pins} (instances (project {S.q(name)} (path "/{root}" (reference {S.q(ref)}) (unit 1)))))')
    x=y=101.6
    for r,(l,v,*f) in parts.items():
        sym(l,r,v,x,y,f[0] if f else '',fields.get(r) or {}); done=set()
        for p in lib(l)[1]:
            pin=f'{r}.{p["number"]}'; X,Y=SC._xform(p['x'],p['y'],x,y,0,None)
            if (X,Y) in done: continue
            n=of.get(pin)
            if n is None:
                if pin in nc: out.append(f'(no_connect (at {X} {Y}) (uuid "{U()}"))'); done.add((X,Y))
                continue
            done.add((X,Y))
            if n[0]=='+' or n in('GND','VBUS','VCC','VDD'): k+=1; sym('power:'+n,f'#PWR{k:03}',n,X,Y)
            else: out.append(f'(label {S.q(n)} (at {X} {Y} 0) (effects (font (size 1.27 1.27))) (uuid "{U()}"))')
            if n in flags: flags=[a for a in flags if a!=n]; k+=1; sym('power:PWR_FLAG',f'#FLG{k:03}','PWR_FLAG',X,Y)
        x+=127
        if x>900: x=101.6; y+=127
    t=re.sub(r'\(lib_symbols\s*\)','(lib_symbols '+' '.join(libs.values())+')',t) if re.search(r'\(lib_symbols\s*\)',t) else t
    assert '(lib_symbols (' in t,t[:800]
    i=t.rindex('(sheet_instances') if '(sheet_instances' in t else t.rstrip().rindex(')')
    t=t[:i]+'\n'.join(out)+'\n'+t[i:]; S.parse(t); Path(sch).write_text(t)
def from_net(text,flags=('VBUS','GND')):
    d=parse(text); res,errs=check(d)
    if errs: raise ValueError(' | '.join(errs))
    sch=create_project(str(ROOT/f'q{next(_n)}'),'t')['schematic']
    write(sch,{r:p[:3] for r,p in res['parts'].items()},d['fields'],res['nets'],set(res['nc']),flags)
    return sch,d
