import json,fd
R=lambda f,*a:(2*g(f,*a,120)-g(f,*a,60))
def g(f,*a):
    r=f(*a); return r[0] if isinstance(r,tuple) else r
for r in json.load(open('/tmp/claude-0/s/507577342354/scratchpad/validation/zt.json')):
    k,*a=r
    if k=='us': z=R(fd.ustrip,*a[:4]); T=a[4]
    if k=='sl': w,b,er,t,T=a; z=R(fd.strip,w,(b-t)/2,(b-t)/2,er,t)
    if k=='dus': *p,T=a; z=R(fd.dustrip,*p)
    if k=='dsl': w,s,b,er,t,T=a; z=R(fd.dstrip,w,s,(b-t)/2,(b-t)/2,er,t)
    if k=='off': *p,T=a; z=R(fd.strip,*p)
    print(k,a[:-2] if k=='us' else a[:-1],'tool %.1f FD %.1f  err %+.1f%%'%(T,z,(T/z-1)*100),flush=True)
