import sys,importlib.util
sys.path.insert(0,sys.argv[2]); import fd
sp=importlib.util.spec_from_file_location('lf',sys.argv[1]); lf=importlib.util.module_from_spec(sp); sp.loader.exec_module(lf)
g=lambda r: r[0] if isinstance(r,tuple) else r
R=lambda f,*a:2*g(f(*a,60))-g(f(*a,30))
def show(k,a,m,z): print(k,a,'mom %.2f fd %.2f %+.2f%%'%(m,z,(m/z-1)*100),flush=True)
for a in ((.15,.2104,1.065,4.5,.035),(.2,.1,.5,4.2,.0175),(.1,.1,1.2,4.5,.035),(.5,.2,.2,4.,.035),(.3,.3,1.,3.5,.07),(.1,.2,.8,4.5,.035)):
    w,h1,h2,er,t=a; show('off',a,lf.impedance(w,h1,er,t,h2),R(fd.strip,*a))
for a in ((.15,.1,.2104,1.065,4.5,.035),(.2,.1,.2,.2,4.2,.0175),(.1,.15,.1,.5,4.2,.035)):
    w,s,h1,h2,er,t=a; show('dstrip',a,2*lf.impedance(w,h1,er,t,h2,s),R(fd.dstrip,*a))
for a in ((.2,.05,.2,4.5,.035),(.2,.1,.2,4.5,.035),(.2,.2,.2,4.5,.035),(.8,.15,1.5,4.5,.035),(.15,.15,.1,4.,.0175),(.3,.1,1.5,10.,0),(.1,.1,.2,4.5,.07),(.5,.5,.2,4.5,.035)):
    w,s,h,er,t=a; show('dus',a,2*lf.impedance(w,h,er,t,None,s),R(fd.dustrip,*a))
for a in ((.2,.2,4.5,.035),(1.,.2,10.,.035),(.1,.5,4.5,0)):
    w,h,er,t=a; show('us',a,lf.impedance(w,h,er,t),R(fd.ustrip,*a))
