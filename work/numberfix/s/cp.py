import sys,time,math; sys.path.insert(0,'.')
import importlib.util as u
s=u.spec_from_file_location('lf','kicad_mcp/line_field.py'); F=u.module_from_spec(s); s.loader.exec_module(F)
def K(k):   # complete elliptic integral by the AGM
    a,b=1.0,math.sqrt(1-k*k)
    while abs(a-b)>1e-14: a,b=(a+b)/2,math.sqrt(a*b)
    return math.pi/(2*a)
def cpwg(w,g,h,er):
    a,b=w/2,w/2+g; k=a/b; k1=math.tanh(math.pi*a/2/h)/math.tanh(math.pi*b/2/h); c=lambda k:math.sqrt(1-k*k)
    q=1/(K(k)/K(c(k))+K(k1)/K(c(k1))); r=K(c(k))/K(k)*K(k1)/K(c(k1)); return 60*math.pi/math.sqrt((1+er*r)/(1+r))*q
for w,g,h in ((2.9,.5,1.53),(2.9,.2,1.53),(1.2,.2,1.53),(1.2,.5,1.53),(.36,.15,.2),(.3,.1,.2),(.2,1,.2),(1,2,1.53)):
    r=[]
    for m in (2,4,8,16):
        W=m*(h+g); t0=time.time(); z=F.impedance(w,h,4.5,0,None,None,((-1,g,W),(1,g,W))); dt=time.time()-t0; r.append(round(z,2))
    print(w,g,h,'cpwg %.2f'%cpwg(w,g,h,4.5),r,'alone %.2f'%F.impedance(w,h,4.5,0),'t35 %.2f'%F.impedance(w,h,4.5,.035,None,None,((-1,g,8*h),(1,g,8*h))),'%.0f ms'%(dt*1e3))
import numpy as np,random
r=random.Random(1); t0=time.time()
for _ in range(60):
    h=r.choice([.1,.2,1.5]); w=r.uniform(.05,3); g=r.choice([.01,.03,.1,.3,1])
    F.impedance(w,h,4.5,.035,None,r.choice([None,.15]),((1,g,3*(h+g)),))
print('60 shapes',time.time()-t0)
