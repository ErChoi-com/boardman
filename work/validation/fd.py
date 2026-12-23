"""2-D electrostatic FD solver, nonuniform grid. Z0 = 1/(c sqrt(C C0))."""
import numpy as np, scipy.sparse as sp, scipy.sparse.linalg as sl
C=299792458.0; E0=8.8541878128e-12
def grid(points, fine, maxd, grow=1.25):
    """points sorted: fine spacing near each point, growing between."""
    out=[points[0]]
    for a,b in zip(points,points[1:]):
        L=b-a; left=[0];right=[0]; d=fine
        while left[-1]+right[-1]<L:
            left.append(left[-1]+d); right.append(right[-1]+d); d=min(d*grow,maxd)
        x=np.array(left); y=L-np.array(right[::-1])
        seg=np.concatenate([x*(L/2)/x[-1], L-(np.array(right[::-1])*(L/2)/right[-1])[1:]])
        out+= [a+v for v in seg[1:]]
    return np.array(out)
def cap(x,y,er,cond):
    """x,y node coords; er(xc,yc) per cell; cond list of (boxes, V); boundary grounded (dirichlet 0) all round. returns energy C for V"""
    nx,ny=len(x),len(y); dx,dy=np.diff(x),np.diff(y)
    xc=(x[1:]+x[:-1])/2; yc=(y[1:]+y[:-1])/2
    e=er(xc[:,None],yc[None,:])*np.ones((nx-1,ny-1))
    ex=np.zeros((nx-1,ny)); ey=np.zeros((nx,ny-1))
    # horizontal edges conductance
    ex[:,:-1]+=e*dy[None,:]/2; ex[:,1:]+=e*dy[None,:]/2; ex/=dx[:,None]
    ey[:-1,:]+=e*dx[:,None]/2; ey[1:,:]+=e*dx[:,None]/2; ey/=dy[None,:]
    idx=np.arange(nx*ny).reshape(nx,ny)
    V=np.zeros((nx,ny)); fix=np.zeros((nx,ny),bool); fix[0,:]=fix[-1,:]=fix[:,0]=fix[:,-1]=True
    t=1e-9
    for (x0,x1,y0,y1),v in cond:
        m=(x[:,None]>=x0-t)&(x[:,None]<=x1+t)&(y[None,:]>=y0-t)&(y[None,:]<=y1+t)
        V[m]=v; fix|=m
    i=np.concatenate([idx[:-1].ravel(),idx[:,:-1].ravel()]);j=np.concatenate([idx[1:].ravel(),idx[:,1:].ravel()]);g=np.concatenate([ex.ravel(),ey.ravel()])
    n=nx*ny
    A=sp.coo_matrix((np.concatenate([-g,-g]),(np.concatenate([i,j]),np.concatenate([j,i]))),shape=(n,n)).tocsr()
    A=A-sp.diags(np.asarray(A.sum(1)).ravel())
    f=fix.ravel(); v=V.ravel().copy(); u=~f
    v[u]=sl.spsolve(A[u][:,u].tocsc(), -A[u][:,f]@v[f])
    return E0*float(v@(A@v))   # = C V^2 sum
def solve(conds,er,xs,ys,fine,far):
    x=grid(sorted(xs),fine,far); y=grid(sorted(ys),fine,far)
    c=cap(x,y,er,conds); c0=cap(x,y,lambda a,b:np.ones(np.broadcast(a,b).shape),conds)
    return c,c0
def ustrip(w,h,er,t,f=60.):
    X=max(20*h,10*w); Y=max(20*h,10*w)
    e=lambda x,y: np.where(y<h,er,1.0)*np.ones(np.broadcast(x,y).shape)
    c,c0=solve([((-w/2,w/2,h,h+t),1.)],e,[-X,-w/2,w/2,X],[0,h]+([h+t] if t else [])+[Y],min(t or h,w,h)/f*3,h)
    return 1/(C*np.sqrt(c*c0)), c/c0
def dustrip(w,s,h,er,t,f=60.):
    X=max(20*h,10*w); Y=X
    e=lambda x,y: np.where(y<h,er,1.0)*np.ones(np.broadcast(x,y).shape)
    c,c0=solve([((-s/2-w,-s/2,h,h+t),1.),((s/2,s/2+w,h,h+t),-1.)],e,[-X,-s/2-w,-s/2,s/2,s/2+w,X],[0,h]+([h+t] if t else [])+[Y],min(t or h,w,h,s)/f*3,h)
    return 2/(C*np.sqrt(c/2*c0/2)), c/c0   # C odd per line = energy/2
def strip(w,h1,h2,er,t,f=60.):
    b=h1+h2+t; X=5*b+w
    c,c0=solve([((-w/2,w/2,h1,h1+t),1.)],lambda x,y: er*np.ones(np.broadcast(x,y).shape),[-X,-w/2,w/2,X],[0,h1]+([h1+t] if t else [])+[b],min(t or h1,w,h1,h2)/f*3,b/20)
    return 1/(C*np.sqrt(c*c0))
def dstrip(w,s,h1,h2,er,t,f=60.):
    b=h1+h2+t; X=5*b+w
    c,c0=solve([((-s/2-w,-s/2,h1,h1+t),1.),((s/2,s/2+w,h1,h1+t),-1.)],lambda x,y: er*np.ones(np.broadcast(x,y).shape),[-X,-s/2-w,-s/2,s/2,s/2+w,X],[0,h1]+([h1+t] if t else [])+[b],min(t or h1,w,h1,h2,s)/f*3,b/20)
    return 2/(C*np.sqrt(c/2*c0/2))
if __name__=='__main__':
    for f in (30,60,120): print(f, ustrip(1.,1.,1.,0,f), ustrip(1,1,4.5,0,f), strip(.5,.5,.5,4.5,0,f))
