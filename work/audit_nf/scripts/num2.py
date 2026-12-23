import sys,math,time
sys.path.insert(0,'/a/wt')
import numpy as np
from kicad_mcp import calculators as C, line_field as F, calculators_more as CM
def T(name,f):
    try: r=f()
    except BaseException as e: r='EXC %s: %s'%(type(e).__name__,str(e)[:150])
    print(name,'->',r,flush=True)
# convergence
for g in ((0.15,.2104,4.5,.035,1.065,None),(0.2,0.2,4.5,.035,None,0.05),(0.2,1.5,4.5,.035,None,0.01),(5,0.1,4.5,.035,None,None),(30,0.1,4.5,.035,None,None),(0.05,0.2,4.5,.2,None,0.05),(100,0.1,4.5,.035,1.0,None),(.2,.02,4.5,.035,1.,0.1),(0.2,0.2,80,.035,None,0.1),(20,.2,4.5,.035,None,.1)):
    r=[]
    for a,b in ((24,6),(48,12),(96,24)):
        F._FLAT,F._SIDE=a,b; F.capacitance.cache_clear(); r.append(F.impedance(*g))
    F._FLAT,F._SIDE=24,6; F.capacitance.cache_clear()
    print('conv',g,['%.3f'%x for x in r],'%+.2f%%'%(100*(r[0]/r[2]-1)))
t=time.time(); 
for i in range(50): F.impedance(0.1+i*1e-4,.2,4.5,.035,None,.1)
print('ms per diff shape',(time.time()-t)/50*1000)
t=time.time(); print(C.width_for_impedance(90,'diff_microstrip',0.2,4.5,.035,.15),'width solve s',time.time()-t)
t=time.time(); print(C.width_for_impedance(90,'diff_stripline',0.6,4.5,.035,.15),'s',time.time()-t)
t=time.time(); print(C.width_for_impedance(50,'stripline',1.2,4.5,.035,None,to_plane_mm=.2),'s',time.time()-t)
# extremes
for w in (1e-3,0.01,.1,1,10,100,1000):
  for h in (1e-3,.05,.2,1.5,10):
    for s in (1e-3,.1,10):
      for k in ('microstrip','stripline'):
        H=h if k=='microstrip' else 2*h+.035
        try:
            z=C.differential(k,w,H,s)['zdiff_ohm']; z1=C.impedance(k,w,H)
            if not(0<z<=2*z1*1.001) or not math.isfinite(z): print('ODD diff',k,w,h,s,z,2*z1)
        except Exception as e: print('EXC',k,w,h,s,type(e).__name__,str(e)[:80])
T('offcentre extreme near=1e-3',lambda:C.stripline(0.2,1.2,4.5,.035,to_plane_mm=1e-3))
T('offcentre wide w=50',lambda:C.stripline(50,1.2,4.5,.035,to_plane_mm=.2))
print('parallel plate w=50', 376.73/2/math.pi and 376.73/math.sqrt(4.5)/(50/.2+50/.965))
T('neg spacing',lambda:C.calc_impedance(.2,'diff_microstrip',.2,spacing_mm=-1))
T('calc_impedance to_plane no height',lambda:C.calc_impedance(.2,'stripline',to_plane_mm=.2))
T('trace 35 A',lambda:C.calc_trace_width(35,10)); T('trace 17.5 int 10C',lambda:C.calc_trace_width(17.5,20,layer='internal',copper_oz=3))
T('trace 1A 10C',lambda:C.calc_trace_width(1,10,length_mm=100))
A=(1/(0.048*10**.44))**(1/.725); print('hand 1A mil2',A,'mm',A/1.37*.0254, 'R 100mm@35C', 1.724e-8*(1+.00393*15)*.1/(A*(2.54e-5)**2))
T('trace 0.5 C rise',lambda:C.calc_trace_width(1,0.5))
T('via .3/1.6/.025',lambda:C.calc_via(.3,1.6,.025,10,3)); 
a=math.pi*(.15**2-.125**2); print('hand via R',1.724e-8*1.6e-3/(a*1e-6),'I',.048*10**.44*(a/.0254**2)**.725)
a2=math.pi*(.175**2-.15**2);print('KiCad convention (drill = finished hole): area',a2,'R',1.724e-8*1.6e-3/(a2*1e-6))
T('via big rise',lambda:C.calc_via(.3,1.6,.025,150)); T('via 40A big',lambda:C.calc_via(10,1.6,.1,10,60))
T('trace res wide',lambda:C.calc_trace_resistance(12,100)); T('trace res 30A demanded',lambda:C.calc_trace_resistance(1,100,current_a=30))
# KiCad 10 IPC-2221 table from memory of its source
K=[(.05,.1,.1,.05,.13,.13,.13),(.05,.1,.1,.05,.13,.25,.13),(.1,.6,.6,.13,.13,.4,.13),(.1,.6,1.5,.13,.13,.5,.13),(.2,.6,3.2,.4,.4,.8,.4),(.2,1.25,3.2,.4,.4,.8,.4),(.2,1.25,6.4,.4,.4,.8,.4),(.2,1.25,12.5,.4,.4,.8,.8),(.25,2.5,12.5,.8,.8,1.5,.8)]
for i,row in enumerate(K):
    got=tuple(CM.IPC2221B_SPACING_MM[c][i] for c in ('B1','B2','B3','B4','A5','A6','A7'))
    print(CM.SPACING_BAND_TOP_V[i],'same' if got==row else ('DIFF',got,row))
for v in (15,15.5,16,300,300.5,301,500,501,1000,-1,float('nan')): T('spacing %s'%v,lambda:CM.electrical_spacing_mm(v,'A5'))
print('hj vs field t=0 microstrip'); 
for u in (.05,.1,.5,1,3,10,20,50): 
    p=C.impedance('microstrip',u*.2,.2,4.5,0); f=F.impedance(u*.2,.2,4.5,0); print(u,'%.2f %.2f %+.2f%%'%(p,f,100*(p/f-1)))
print('thick: ',[ '%s: %+.1f%%'%((w,t),100*(C.impedance('microstrip',w,.2,4.5,t)/F.impedance(w,.2,4.5,t)-1)) for w in (.05,.1,.2,.5) for t in (.018,.035,.07,.105)])
print('stripline centred wadell vs field',[ '%s: %+.1f%%'%((w,t),100*(C.impedance('stripline',w,.5,4.5,t)/F.impedance(w,(.5-t)/2,4.5,t,(.5-t)/2)-1)) for w in (.05,.1,.3,1,5) for t in (0,.018,.035,.07,.2)])
