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
two('2.9 alone',lambda b:0)
for g in(.5,.2): two(f'2.9 pour {g}',lambda b:z2(b,F,"GND",full,g))
two('1.2 pour .2',lambda b:z2(b,F,"GND",full,.2),1.2); two('1.2 alone',lambda b:0,1.2)
two('2.9 one side .2',lambda b:z2(b,F,"GND",R(100.5,71.65,149.5,89.5)))
two('2.9 +3V3 pour .2',lambda b:z2(b,F,"+3V3",full,.2)); two('2.9 no-net pour .2',lambda b:z2(b,F,None,full,.2))
two('2.9 halfway pour .2',lambda b:z2(b,F,"GND",R(100.5,50.5,125,89.5),.2))
two('2.9 taper gap .1->5.1',lambda b:[z2(b,F,"GND",((100.5,70+s*(1.45+.1)),(149.5,70+s*(1.45+6)),(149.5,70+s*18),(100.5,70+s*18))) for s in(-1,1)])
two('2.9 thin .3 pour strip at .2, both',lambda b:[z2(b,F,"GND",R(100.5,min(a,c),149.5,max(a,c))) for a,c in((71.65,71.95),(68.35,68.05))])
two('2.9 unfilled',lambda b:z2(b,F,"GND",full,.2),fill=False)
def later(b): pass
two('2.9 OTHER track both .2',lambda b:[T(b,"+3V3",F,(105,70+s*(1.45+.2+.5)),(145,70+s*2.15),1.0) for s in(-1,1)])
two('1.2 GND TRACK both sides .2',lambda b:[T(b,"GND",F,(105,70+s*(.6+.2+1.5)),(145,70+s*2.3),3.0) for s in(-1,1)],1.2)
two('comb pour: .7 mm teeth/.7 gaps at .1',lambda b:[z2(b,F,"GND",R(105+1.4*i,70+min(s*1.55,s*8),105.7+1.4*i,70+max(s*1.55,s*8))) for i in range(28) for s in(-1,1)])
def pr(name,w,gap,clr,sides=(1,),between=False,t=90,k=2):
    def pl(b):
        y=70; d=(w+gap)/2
        T(b,"USB_D+",F,(105,y-d),(145,y-d),w); T(b,"USB_D-",F,(105,y+d),(145,y+d),w); z2(b,B,"GND",full)
        if between: z2(b,F,"GND",full,clr)
        elif clr is not None:
            for s in sides: a=y+s*(d+w/2+clr); z2(b,F,"GND",R(100.5,min(a,y+s*18),149.5,max(a,y+s*18)))
    go(name,pl,{"USB_*":t},layers=2,stack=S2)
pr('pair .8/.15 alone',.8,.15,None); pr('pair both .2',.8,.15,.2,(-1,1)); pr('pair one side',.8,.15,.2,(1,))
pr('pair .8 gap 1.0, pour .2 all round AND between',.8,1.0,.2,between=True)
pr('pair .8 gap 1.0, pour outside only',.8,1.0,.2,(-1,1))
pr('pair 1.2 gap 1.0, pour between',1.2,1.0,.2,between=True,t=100)
go('inner In1 pour .15 beside',lambda b:(T(b,"SIG",I1,(105,70),(145,70),.15),[z2(b,l,"GND",full) for l in(F,I2)],z2(b,I1,"GND",full,.15)),{"SIG":50})
go('inner alone',lambda b:(T(b,"SIG",I1,(105,70),(145,70),.15),[z2(b,l,"GND",full) for l in(F,I2)]),{"SIG":50})
go('own-net pour',lambda b:(base(b,2.9),z2(b,F,"SIG",full)),{"SIG":50},layers=2,stack=S2)
