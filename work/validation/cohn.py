import math
def K(k):
    a,b=1.,math.sqrt(1-k*k)
    while abs(a-b)>1e-15: a,b=(a+b)/2,math.sqrt(a*b)
    return math.pi/2/a
def zd(w,s,b,er):
    k=math.tanh(math.pi*w/2/b)/math.tanh(math.pi*(w+s)/2/b); return 60*math.pi/math.sqrt(er)*K(math.sqrt(1-k*k))/K(k)
def zs(w,b,er):
    k=math.tanh(math.pi*w/2/b); return 30*math.pi/math.sqrt(er)*K(math.sqrt(1-k*k))/K(k)
if __name__=='__main__':
    import sys; sys.path[:0]=['/v','/repo']; import kicad_mcp; from kicad_mcp import calculators as C
    for w,s,b in ((.15,.1,.6),(.1,.1,.4),(.2,.1,1.),(.15,.15,.6),(.3,.2,.6),(.2,.4,.4),(.3,.6,.6),(.1,.05,.4)):
        d=C.differential('stripline',w,b,s,4.5,0)['zdiff_ohm']; print(w,s,b,round(d,1),round(zd(w,s,b,4.5),1),'%+.1f%%'%(100*(d/zd(w,s,b,4.5)-1)),'single',round(C.stripline(w,b,4.5,0)['z0_ohm'],2),round(zs(w,b,4.5),2))
