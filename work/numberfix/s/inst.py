import sys; sys.path.insert(0,'/n/fzw')
import collections,glob
from kicad_mcp import schematic as SC, sexpr as S
for f in sorted(glob.glob('/usr/share/kicad/demos/**/*.kicad_sch',recursive=True)+glob.glob('/repo/examples/**/*.kicad_sch',recursive=True)):
    s=SC.Sch(f); one=[];many=[];n=0
    for _,_,t in s.placed():
        r=SC._prop(t,'Reference'); n+=1
        i=S.first(t,'instances')
        rs={(p[1],S.first(q,'reference')[1]) for p in S.find(i,'project') for q in S.find(p,'path')} if i else set()
        refs={b for a,b in rs}
        if refs and r not in refs: one.append((r,sorted(rs)[:3]))
        elif len(refs)>1: many.append(r)
    if one or many: print(f.split('kicad/')[-1],n,'stale',len(one),one[:3],'multi',len(many))
