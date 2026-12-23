import sys; T0=open('/a/scripts/layout.py').read().replace('/a/wt','/a/wt3').split("p=go('F over In1'")[0]; exec(T0)
import time
S2=((1,1.53),)
def z2(b,layer,net,poly,clr=.01,prio=0):
    z=pcbnew.ZONE(b); z.SetLayer(layer); z.SetAssignedPriority(prio); z.SetLocalClearance(round(clr*1e6)); z.SetMinThickness(100000)
    if net: z.SetNet(b.FindNet(net))
    o=z.Outline(); o.NewOutline()
    for q in poly: o.Append(V.xy(*q))
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER); b.Add(z); return z
R=lambda a,b_,c,d:((a,b_),(c,b_),(c,d),(a,d))
def base(b,w,l=F): T(b,"SIG",l,(105,70),(145,70),w); z2(b,B,"GND",R(100.5,50.5,149.5,89.5))
def two(name,extra,w=2.9,t={"SIG":50},**k): 
    s=time.time(); go(name,lambda b:(base(b,w),extra(b)),t,layers=2,stack=S2,**k); print('   %.1fs'%(time.time()-s))
full=R(100.5,50.5,149.5,89.5)

two('2.9 no-net 1 mm strips at .2',lambda b:[z2(b,F,None,R(100.5,min(a,c),149.5,max(a,c))) for a,c in((71.65,72.65),(68.35,67.35))])
