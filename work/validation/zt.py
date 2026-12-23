import sys,json
sys.path.insert(0,'/repo')
from kicad_mcp import calculators as C
o=[]
for w,h,er,t in [(.1,.2,4.5,.035),(.36,.2,4.5,.035),(.2,.2104,4.4,.035),(.3,1.5,4.5,.035),(3,1.53,4.5,.035),(1,.1,4.2,.035),(.2,.2,10,.018)]:
    o.append(['us',w,h,er,t,C.microstrip(w,h,er,t)['z0_ohm'],C.microstrip(w,h,er,t)['er_eff'],None])
for w,b,er,t in [(.5,1.,4.5,0),(.1,.4,4.2,.0175),(.2,.5,4.5,.035),(.5,.5,4.5,.035)]:
    o.append(['sl',w,b,er,t,C.stripline(w,b,er,t)['z0_ohm']])
for w,s,h,er,t in [(.2,.2,.2104,4.4,.035),(.2,.1,.2104,4.4,.035),(.15,.15,.1,4.2,.035),(.25,.15,.2,4.5,.035),(.8,.15,1.53,4.5,.035),(.5,.2,1.53,4.5,.035),(.3,.6,.2,4.5,.035),(.2,.13,.11,4.05,.035)]:
    o.append(['dus',w,s,h,er,t,C.differential('microstrip',w,h,s,er,t)['zdiff_ohm']])
for w,s,b,er,t in [(.2,.2,.5,4.5,0),(.1,.1,.4,4.2,.0175),(.15,.1,.6,4.5,.035)]:
    o.append(['dsl',w,s,b,er,t,C.differential('stripline',w,b,s,er,t)['zdiff_ohm']])
# offset: JLC04161H-7628 L2: prepreg .2104, core 1.065, t .0152
for w,h1,h2,er,t in [(.15,.2104,1.065,4.5,.0152),(.2,.11,1.265,4.5,.0152),(.3,.2,1.2,4.5,.035)]:
    o.append(['off',w,h1,h2,er,t,C.stripline(w,h1+h2+t,er,t)['z0_ohm']])
json.dump(o,open('/v/zt.json','w'))
