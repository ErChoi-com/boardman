import sys,time,math
sys.path.insert(0,'/v')
import importlib.util
sp=importlib.util.spec_from_file_location('lf',sys.argv[1]); lf=importlib.util.module_from_spec(sp); sp.loader.exec_module(lf)
import _validation as V
m=0
for w,b in ((.05,1),(.3,1),(1,1),(5,1),(30,1)):
    print('cohn1',w,round(lf.impedance(w,b/2,4.,0,b/2)/V.cohn_stripline(w,b,4.)-1,5))
for w in (.15,.5,1.,4):
  for s in (.01,.05,.1,.5,2): print('cohn2',w,s,round(lf.impedance(w,.5,4.,0,.5,s)/(V.cohn_coupled(w,s,1.,4.)/2)-1,5))
t=time.time(); n=200
for i in range(n): lf.capacitance(.2+i*1e-6,.2,4.5,.035,None,.1)
print('ms each',(time.time()-t)/n*1e3)
