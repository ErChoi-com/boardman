import sys,json
sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/validation'); import fd
g=lambda r:r[0] if isinstance(r,tuple) else r
e={"us":[],"sl":[]}
for k,a,z in json.load(open('/tmp/claude-0/s/507577342354/scratchpad/numberfix/tab.json')):
    f=fd.dustrip if k=="us" else fd.dstrip
    r=2*g(f(*a,48))-g(f(*a,24)); e[k].append((round((z/r-1)*100,2),a))
for k in e: print(k,len(e[k]),min(e[k]),max(e[k]))
# strip between different dielectrics: weighted er against the field solver
import numpy as np
for w,h1,h2,e1,e2,t in ((.15,.2,1.0,4.6,3.8,.035),(.2,.1,.5,3.6,4.6,.035),(.15,.2,.2,3.5,4.5,.0175)):
    def Z(f):
        b=h1+h2+t;X=5*b+w
        c,c0=fd.solve([((-w/2,w/2,h1,h1+t),1.)],lambda x,y:np.where(y<h1,e1,np.where(y>h1+t,e2,(e1+e2)/2))*np.ones(np.broadcast(x,y).shape),[-X,-w/2,w/2,X],[0,h1,h1+t,b],min(t,w,h1)/f*3,b/20)
        return 1/(fd.C*np.sqrt(c*c0)), fd.strip(w,h1,h2,(e1/h1+e2/h2)/(1/h1+1/h2),t,f)
    a,b=Z(48); print('two er',w,h1,h2,e1,e2,round(a,2),round(b,2),'%+.2f%%'%((b/a-1)*100))
