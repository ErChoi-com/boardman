import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/validation'); import fd, numpy as np
def Z(w,sh,t,f):
    h=sum(x for x,_ in sh); tops=np.cumsum([x for x,_ in sh]); X=8*h+3*w; H=10*h+3*w
    def er(x,y):
        out=np.ones(np.broadcast(x,y).shape); lo=0
        for top,(d,e) in zip(tops,sh): out=np.where((y>lo)&(y<top),e,out); lo=top
        return out
    c,c0=fd.solve([((-w/2,w/2,h,h+t),1.)],er,[-X,-w/2,w/2,X],[0,*tops,h+t,H],min(t,w,*[x for x,_ in sh])/f*3,H/20)
    return 1/(fd.C*np.sqrt(c*c0))
for w,sh in ((.2,[(.2,3.),(.4,6.)]),(.2,[(.4,6.),(.2,3.)]),(1.,[(.2,3.),(.4,6.)]),(1,[(.4,6.),(.2,3.)]),(.2,[(.1,4.2),(.1,4.6)]),(.2,[(1.2,4.5),(.1,3.9)]),(.2,[(1.2,4.5),(.1,4.5)]),(2.4,[(1.2,4.5),(.1,4.5)])):
    h=sum(x for x,_ in sh); e=h/sum(x/y for x,y in sh)
    a=Z(w,sh,.035,48); b=Z(w,[(x,e) for x,_ in sh],.035,48); print(w,sh,'(plane first)',round(e,3),round(a,2),round(b,2),'%+.1f%%'%((b/a-1)*100))
