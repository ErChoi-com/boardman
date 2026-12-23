# general cross-section, no symmetry: conductors as rectangles (x0,x1,y0,y1,V); y=0 plane optional
import numpy as np, math
def solve(cons,h,er,n,xb,ytop,air,floor=True,sub=None):
    xs=sorted({-xb,xb}|{c[0] for c in cons}|{c[1] for c in cons}); ys=sorted({0,h,ytop}|{c[2] for c in cons}|{c[3] for c in cons}|({min(ytop,3*h+h)}))
    xs=[x for x in xs if -xb<=x<=xb]
    def g(p):
        o=[p[0]]
        for a,b in zip(p,p[1:]):
            t=np.linspace(0,1,n+1)[1:]; o+=list(a+(b-a)*(.85*t**2*(3-2*t)+.15*t))
        return np.array(o)
    # intermediate points near conductors to keep grading
    ext=[]
    for a,b in zip(xs,xs[1:]): ext+=[a]+([a+(b-a)*.1,b-(b-a)*.1] if b-a>4*h else [])
    x=g(ext+[xs[-1]]); y=g(ys); nx,ny=len(x),len(y)
    ym=(y[1:]+y[:-1])/2; e=np.where((ym<h)&(not air),er,1.0); dx,dy=np.diff(x),np.diff(y)
    ey=np.zeros(ny); ey[:-1]+=e*dy/2; ey[1:]+=e*dy/2; gx=ey[None]/dx[:,None]
    ex=np.zeros(nx); ex[:-1]+=dx/2; ex[1:]+=dx/2; gy=ex[:,None]*(e/dy)[None]
    V=np.zeros((nx,ny)); f=np.zeros((nx,ny),bool); f[0]=f[-1]=True; f[:,-1]=True; f[:,0]=True if floor else False
    for a,b,c,d,v in cons:
        m=(x[:,None]>=a-1e-9)&(x[:,None]<=b+1e-9)&(y[None]>=c-1e-9)&(y[None]<=d+1e-9); f|=m; V[m]=v
    D=np.zeros((nx,ny)); D[:-1]+=gx; D[1:]+=gx; D[:,:-1]+=gy; D[:,1:]+=gy
    A_=[];B=[]
    for i in range(nx):
        A=np.diag(D[i])-np.diag(gy[i],1)-np.diag(gy[i],-1); b=np.zeros(ny); F=f[i]; A[F]=0; A[F,F]=1; b[F]=V[i,F]
        if i:
            m=(np.where(F,0,-gx[i-1]))[:,None]*Ai; A=A-m*up[None]; b=b-m@bp
        up=np.where(F,0,-gx[i] if i<nx-1 else 0.); Ai=np.linalg.inv(A); bp=b; A_.append((Ai,up)); B.append(b)
    v=np.zeros((nx,ny))
    for i in range(nx-1,-1,-1):
        Ai,up=A_[i]; v[i]=Ai@(B[i]-(up*v[i+1] if i<nx-1 else 0))
    return ((gx*np.diff(v,axis=0)**2).sum()+(gy*np.diff(v,axis=1)**2).sum())*8.8541878e-12
def Z(cons,h,er,xb,ytop,pair=False,floor=True):
    def z(n):
        c,c0=(solve(cons,h,er,n,xb,ytop,a,floor) for a in (False,True)); return 1/(299792458*math.sqrt(c*c0))
    a,b=z(7),z(14); r=2*b-a
    return r*4/ (1) /1 if pair else r   # pair: W=C_diff*(2V)^2/2 ... see below
t=.035
def se(w,h,gnd=None,**k):
    c=[(-w/2,w/2,h,h+t,1)]; xb=max(12*h,6*w)
    if gnd is not None: c+=[(-xb,-w/2-gnd,h,h+t,0),(w/2+gnd,xb,h,h+t,0)]
    return Z(c,h,4.5,xb,12*h+t,**k)
print('control .36/.2 alone %.1f'%se(.36,.2)); print('.36/.2 GND at .2: %.1f, at .15: %.1f'%(se(.36,.2,.2),se(.36,.2,.15)))
print('2-layer 1.53: w .8 alone %.1f, GND .2 %.1f'%(se(.8,1.53),se(.8,1.53,.2)))
print('2-layer 1.53: w 1.2 alone %.1f, GND .2 %.1f'%(se(1.2,1.53),se(1.2,1.53,.2)))
def pair(w,s,h,gnd=None):
    xb=max(12*h,6*w); c=[(-s/2-w,-s/2,h,h+t,1),(s/2,s/2+w,h,h+t,-1)]
    if gnd is not None: c+=[(-xb,-s/2-w-gnd,h,h+t,0),(s/2+w+gnd,xb,h,h+t,0)]
    # sum g dV^2 = C_odd(1)+C_odd(1) = 2 C_odd ; Zodd=1/(c sqrt(CC0)) with C=W/2 -> Zodd=2*r ; Zdiff=4r
    return 4*Z(c,h,4.5,xb,12*h+t)
print('pair .8/.15/1.53 alone %.1f; GND .2 %.1f'%(pair(.8,.15,1.53),pair(.8,.15,1.53,.2)))
print('pair .25/.15/.2 alone %.1f; GND .2 %.1f'%(pair(.25,.15,.2),pair(.25,.15,.2,.2)))
# partial planes: ground conductor at depth, far plane floor at y=0 1.1+.035 lower; dielectric all below track
def part(x0,x1,w=.36,h=.2,H=1.135):
    top=H+h; c=[(-w/2,w/2,top,top+t,1),(x0,x1,H-t,H,0)]
    return Z(c,top,4.5,8,8)
print('plane full %.1f'%part(-7.9,7.9)); print('plane edge at track centre +.02 (rest far plane 1.3mm down): %.1f'%part(-7.9,.02)); print('strip .6 wide as plane %.1f'%part(-.3,.3)); 
