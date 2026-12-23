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
def pr(name,w,gap,clr,sides=(1,),between=False,t=90,k=2):
    def pl(b):
        y=70; d=(w+gap)/2
        T(b,"USB_D+",F,(105,y-d),(145,y-d),w); T(b,"USB_D-",F,(105,y+d),(145,y+d),w); z2(b,B,"GND",full)
        if between: z2(b,F,"GND",full,clr)
        elif clr is not None:
            for s in sides: a=y+s*(d+w/2+clr); z2(b,F,"GND",R(100.5,min(a,y+s*18),149.5,max(a,y+s*18)))
    go(name,pl,{"USB_*":t},layers=2,stack=S2)

pr('one side, target 86',.8,.15,.2,(1,),t=86); pr('both sides 86',.8,.15,.2,(-1,1),t=86)
pr('pair .8 gap1 between, target 120',.8,1.0,.2,between=True,t=120)
pr('pair 1.2 gap 3, pour all round, target 100',1.2,3.0,.2,between=True,t=100)
pr('pair .8 gap 3, pour all round, target 120',.8,3.0,.2,between=True,t=120)
pr('pair 2.9 gap 3 pour all round t 80',2.9,3.0,.2,between=True,t=80)
two('taper gap .1->2.1 over 49 mm',lambda b:[z2(b,F,"GND",((100.5,70+s*1.55),(149.5,70+s*3.55),(149.5,70+s*18),(100.5,70+s*18))) for s in(-1,1)])
two('taper gap .1->1.1 over 49 mm',lambda b:[z2(b,F,"GND",((100.5,70+s*1.55),(149.5,70+s*2.55),(149.5,70+s*18),(100.5,70+s*18))) for s in(-1,1)])
