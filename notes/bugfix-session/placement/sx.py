import re,math
def parse(t):
    st=[[]]
    for m in re.finditer(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)',t):
        if m[2]=='(':st.append([])
        elif m[2]==')':
            x=st.pop();st[-1].append(x)
        else: st[-1].append(m[1] if m[1] is not None else m[3])
    return st[0][0]
def get(n,k): return next((c for c in n if isinstance(c,list) and c and c[0]==k),None)
def fps(path):
    """independent of pcbnew: {ref: dict} from the board file text"""
    out={}
    for n in parse(open(path,encoding='utf-8').read()):
        if not(isinstance(n,list) and n[0]=='footprint'):continue
        at=[float(v) for v in get(n,'at')[1:]]+[0]
        props={c[1]:c[2] for c in n if isinstance(c,list) and c[0]=='property'}
        pads=[(p[2],[float(v) for v in get(p,'at')[1:3]],p[1]) for p in n if isinstance(p,list) and p[0]=='pad']
        a=get(n,'attr')
        out[props['Reference']]=dict(lib=n[1],at=at[:3],bottom=get(n,'layer')[1]=='B.Cu',pads=pads,attr=a[1:] if a else [],props=props)
    return out
def middle(f,off=(0,0)):
    ps=[p for t,p,_ in f['pads'] if t!='np_thru_hole']
    x0,y0,r=f['at']
    if ps:
        xs=[p[0] for p in ps];ys=[p[1] for p in ps]
        mx,my=(min(xs)+max(xs))/2,(min(ys)+max(ys))/2
    else: mx=my=0
    mx+=off[0]; my+=-off[1] if f['bottom'] else off[1]
    a=math.radians(r); c,s=math.cos(a),math.sin(a)
    # Y-down screen, CCW as seen: x'=x c + y s ; y'=-x s + y c ; then Y up
    return x0+mx*c+my*s, -(y0-mx*s+my*c)

def _shape(p):
    """points (own transform) whose box is the pad's copper, relative to the footprint, Y down, footprint at 0 degrees"""
    kind=p[3];at=[float(v) for v in get(p,'at')[1:]]+[0];sz=[float(v) for v in get(p,'size')[1:3]]
    d=get(p,'drill');o=get(d,'offset') if d else None;ox,oy=[float(v) for v in o[1:3]] if o else (0,0)
    return kind,at,sz,(ox,oy)
def copper_middle(f,raw,off=(0,0)):
    x0,y0,r=f['at'];L=[];R=[];T=[];B=[];cust=False
    for p in raw:
        ly=get(p,'layers')[1:]
        if p[2]=='np_thru_hole' or not any(l.endswith('.Cu') for l in ly):continue
        kind,at,(w,h),(ox,oy)=_shape(p)
        a=math.radians(at[2]-r);c,s=math.cos(a),math.sin(a)
        rot=lambda u,v:(at[0]+u*c+v*s,at[1]-u*s+v*c)
        pts=[]
        if kind=='circle': m=rot(ox,oy);pts=[(m,w/2)]
        elif kind=='oval':
            q=min(w,h)/2;e=(w/2-q,0) if w>h else (0,h/2-q);pts=[(rot(ox+k*e[0],oy+k*e[1]),q) for k in(-1,1)]
        elif kind=='roundrect':
            q=min(w,h)*float(get(p,'roundrect_rratio')[1]);pts=[(rot(ox+i*(w/2-q),oy+j*(h/2-q)),q) for i in(-1,1) for j in(-1,1)]
        elif kind=='custom':
            cust=True;an=get(get(p,'options'),'anchor')[1]
            pts=[(rot(0,0),w/2)] if an=='circle' else [(rot(i*w/2,j*h/2),0) for i in(-1,1) for j in(-1,1)]
            for g in get(p,'primitives')[1:]:
                wd=get(g,'width');q=float(wd[1])/2 if wd else 0
                if g[0]=='gr_poly': pts+=[(rot(float(v[1]),float(v[2])),q) for v in get(g,'pts')[1:] if v[0]=='xy']+[(rot(float(m[1]),float(m[2])),q) for v in get(g,'pts')[1:] if v[0]=='arc' for m in v[1:]]
                elif g[0]=='gr_circle':
                    c0=[float(v) for v in get(g,'center')[1:3]];e=[float(v) for v in get(g,'end')[1:3]];pts.append((rot(*c0),math.dist(c0,e)+q))
                elif g[0]=='gr_line':pts+=[(rot(*[float(v) for v in get(g,k)[1:3]]),q) for k in('start','end')]
                elif g[0]=='gr_rect':
                    s1,e1=[[float(v) for v in get(g,k)[1:3]] for k in('start','end')];pts+=[(rot(u,v),q) for u in(s1[0],e1[0]) for v in(s1[1],e1[1])]
                elif g[0]=='gr_arc':pts+=[(rot(*[float(v) for v in get(g,k)[1:3]]),q) for k in('start','mid','end')]
        else: pts=[(rot(ox+i*w/2,oy+j*h/2),0) for i in(-1,1) for j in(-1,1)]
        for (u,v),q in pts:L.append(u-q);R.append(u+q);T.append(v-q);B.append(v+q)
    mx,my=((min(L)+max(R))/2,(min(T)+max(B))/2) if L else (0,0)
    mx+=off[0]; my+=-off[1] if f['bottom'] else off[1]
    a=math.radians(r);c,s=math.cos(a),math.sin(a)
    return x0+mx*c+my*s,-(y0-mx*s+my*c),cust
def rawpads(path):
    return {next(c[2] for c in n if isinstance(c,list) and c[0]=='property' and c[1]=='Reference'):[p for p in n if isinstance(p,list) and p[0]=='pad'] for n in parse(open(path,encoding='utf-8').read()) if isinstance(n,list) and n[0]=='footprint'}
