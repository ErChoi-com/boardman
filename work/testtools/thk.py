import sys,math; sys.path[:0]=['/repo']
import kicad_mcp
from kicad_mcp import calculators as C
for er in (1.0,2.2,4.5):
  for t in (.0175,.035,.07):
    for w in (.2,.4,.8,2.):
      h=.2; z=C.microstrip(w,h,er,t)["z0_ohm"]; f=C.microstrip(w,h,er,0)["z0_ohm"]; b=C.microstrip(w+1.25*t/math.pi*(1+math.log(2*h/t)),h,er,0)["z0_ohm"]
      print(er,t,w,f"{z:.2f} flat {f/z-1:+.4f} bahl {b/z-1:+.4f}")
print(C.microstrip(.2,1.3,4.5,.035)["z0_ohm"], C.microstrip(.2,.1,4.5,.035)["z0_ohm"])
print(C.width_for_impedance(50,'microstrip',1.3), C.width_for_impedance(50,'microstrip',.1))
