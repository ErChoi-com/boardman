import sys,math,time,re,itertools
sys.path.insert(0,'/a/wt')
import numpy as np
from kicad_mcp import calculators as C, line_field as F, calculators_more as CM
# own FV solver: half plane x>=0. strips with nodes; energy method; block tridiagonal direct
def graded(pts,n,ratio_first):
    # pts: breakpoints; cosine-ish clustering to both ends of each interval
    out=[pts[0]]
    for a,b in zip(pts,pts[1:]):
        t=np.linspace(0,1,n+1)[1:]
        s=t**2*(3-2*t)            # clusters at both ends
        s=0.85*s+0.15*t
        out+=list(a+(b-a)*s)
    return np.array(out)
def fd(w,h,er,t,above,gap,n,sheets=None,air=False,mask=None):
    # sheets: [(th,er)] from plane upward filling h. above None => air to big box
    L=0 if gap is None else gap/2
    big=12*max(h,w,(gap or 0))+ (0)
    top = h+t+above if above is not None else h+t+big
    X=[0]+([L] if L else [])+([L+w] if gap else [w/2])
    xr=X[-1]; X+= [xr+2*h+w*0.5, xr+big]
    x=graded(X,n,0)
    ys=[0]
    acc=0
    sh=sheets or [(h,er)]
    for th,_ in sh: acc+=th; ys.append(acc)
    if t: ys.append(h+t)
    if above is None: ys+=[h+t+2*h+0.5*w, top]
    else: ys.append(top)
    y=graded(ys,n,0)
    nx,ny=len(x),len(y)
    ym=(y[1:]+y[:-1])/2; xm=(x[1:]+x[:-1])/2
    e=np.ones(ny-1)*(1.0 if above is None else er)
    acc=0
    for th,eps in sh:
        e[(ym>acc)&(ym<acc+th)]=eps; acc+=th
    if air: e[:]=1
    dx=np.diff(x);dy=np.diff(y)
    # edges conductances
    # horizontal edge (i,i+1) at node j: sum over cells above/below e*dy/2/dx
    ey=np.zeros(ny); ey[:-1]+=e*dy/2; ey[1:]+=e*dy/2
    gx=ey[None,:]/dx[:,None]
    ex=np.zeros(nx); ex[:-1]+=dx/2; ex[1:]+=dx/2
    gy=ex[:,None]*(e/dy)[None,:]
    V=np.zeros((nx,ny)); fixed=np.zeros((nx,ny),bool)
    fixed[:,0]=True; fixed[:,-1]=True; fixed[-1,:]=True
    if gap is not None: fixed[0,:]=True
    x0=L if gap else 0; eps=1e-9
    tr=(x[:,None]>=x0-eps)&(x[:,None]<=x0+(w if gap else w/2)+eps)&(y[None,:]>=h-eps)&(y[None,:]<=h+t+eps)
    fixed|=tr; V[tr]=1
    # block thomas over x
    D=np.zeros((nx,ny)); 
    D[:-1]+=gx; D[1:]+=gx; D[:,:-1]+=gy; D[:,1:]+=gy
    Ap=[];bp=[]
    for i in range(nx):
        A=np.diag(D[i])-np.diag(gy[i],1)-np.diag(gy[i],-1); b=np.zeros(ny)
        f=fixed[i]; A[f]=0; A[f,f]=1; b[f]=V[i,f]
        if i:
            lo=np.diag(np.where(f,0,-gx[i-1])); m=lo@Ainv
            A=A-m@up; b=b-m@bprev
        up=np.diag(np.where(f,0,-gx[i] if i<nx-1 else 0.0))
        Ainv=np.linalg.inv(A); bprev=b; Ap.append((Ainv,up));bp.append(b)
    v=np.zeros((nx,ny))
    for i in range(nx-1,-1,-1):
        Ainv,up=Ap[i]; r=bp[i]-(up@v[i+1] if i<nx-1 else 0); v[i]=Ainv@r
    W=(gx*np.diff(v,axis=0)**2).sum()+(gy*np.diff(v,axis=1)**2).sum()
    return W*8.8541878128e-12*(1 if gap else 2)     # C of one line to ground/odd wall
def zfd(w,h,er,t,above,gap,n=14,sheets=None):
    def z(n):
        c=fd(w,h,er,t,above,gap,n,sheets); c0=fd(w,h,er,t,above,gap,n,sheets,air=True)
        return 1/(299792458*math.sqrt(c*c0))
    a,b=z(n),z(2*n); return b+(b-a)   # first order extrap (corner singularity)
rows=[(0.15,.2104,4.5,.035,1.065,None),(0.3,0.2,4.5,.035,None,None),(0.3,0.2,4.5,.035,None,0.1),(0.12,0.1,4.2,.035,None,0.15),
 (0.1,1.5,4.5,.035,None,None),(3,0.2,4.5,.035,None,None),(0.2,0.2,4.5,.035,0.8,0.1),(0.2,0.1,4.5,.07,0.1,0.1),(0.1,0.2,4.5,.105,None,0.08),(0.05,0.05,10,.035,None,0.05),
 (0.1,0.2,4.5,.035,None,0.02),(2,0.2,4.5,.035,1.0,None),(0.2,0.05,4.5,.035,1.2,0.1)]
print("w h er t above gap | mine  line_field(odd/single)  wadell/product")
for w,h,er,t,ab,g in rows:
    m=zfd(w,h,er,t,ab,g); f=F.impedance(w,h,er,t,ab,g)
    k='microstrip' if ab is None else 'stripline'
    H=h if ab is None else h+t+ab
    p=(C.impedance(k,w,H,er,t,None,to_plane_mm=None if ab is None else min(h,ab)) if g is None else C.impedance('diff_'+k,w,H,er,t,g,to_plane_mm=None if ab is None else min(h,ab))/2)
    print(w,h,er,t,ab,g,'| %.2f  %.2f (%+.1f%%)  prod %.2f (%+.1f%%)'%(m,f,100*(f/m-1),p,100*(p/m-1)),flush=True)
print("two sheets: (w, sheets bottom up)")
for w,sh in ((0.1,[(.15,3),(.15,6)]),(0.1,[(.15,6),(.15,3)]),(1.0,[(.15,3),(.15,6)]),(0.03,[(.15,6),(.15,3)]),(.1,[(.05,2.2),(.25,4.5)]),(.1,[(.25,4.5),(.05,2.2)]),(.1,[(.15,4.2),(.15,4.6)])):
    e=C.stacked_er(sh); H=sum(a for a,_ in sh)
    m=zfd(w,H,e,0.035,None,None,sheets=sh); p=C.impedance('microstrip',w,H,e,0.035)
    print(w,sh,'mine %.2f product %.2f (%+.1f%%)'%(m,p,100*(p/m-1)),flush=True)
