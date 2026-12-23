import re
D='/tmp/claude-0/s/507577342354/scratchpad/audit_nf/wt8/examples/NodeX-F407/NodeX-F407/'
for f in('mcu','usb_can'):
    t=open(D+f+'.kicad_sch').read()
    L=[(m[1],m[2],float(m[3]),float(m[4])) for m in re.finditer(r'\((global_label|label) "([^"]*)".*?\(at ([\d.\-]+) ([\d.\-]+)',t,re.S)]
    Wz=[tuple(map(float,m.groups())) for m in re.finditer(r'\(wire\s*\(pts\s*\(xy ([\d.\-]+) ([\d.\-]+)\) \(xy ([\d.\-]+) ([\d.\-]+)\)',t)]
    J=[tuple(map(float,m.groups())) for m in re.finditer(r'\(junction\s*\(at ([\d.\-]+) ([\d.\-]+)\)',t)]
    on=lambda p,w:min(w[0],w[2])-1e-6<=p[0]<=max(w[0],w[2])+1e-6 and min(w[1],w[3])-1e-6<=p[1]<=max(w[1],w[3])+1e-6 and abs((w[2]-w[0])*(p[1]-w[1])-(w[3]-w[1])*(p[0]-w[0]))<1e-6
    print(f,len(Wz),'wires')
    for k,n,x,y in L:
        if 'USB_D' not in n: continue
        seen=set(); todo=[(x,y)]; ws=[]
        while todo:
            p=todo.pop()
            for i,w in enumerate(Wz):
                if i in seen: continue
                ends=((w[0],w[1]),(w[2],w[3]))
                if (p in ends) or (on(p,w)):
                    seen.add(i); ws.append(w); todo+=list(ends)
                    todo+=[q for v in Wz for q in((v[0],v[1]),(v[2],v[3])) if on(q,w)]
        print('  ',k,n,(x,y),'wires',ws,'labels on it',[q[1] for q in L if any(on((q[2],q[3]),w) for w in ws)],'junctions',[j for j in J if any(on(j,w) for w in ws)])
