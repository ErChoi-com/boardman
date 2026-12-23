from h import *
from kicad_mcp.design_check import check_design,worst_case
from kicad_mcp.check_voltages import check_voltages
from kicad_mcp.stress import check_stress
t=time.time()
s=mk('''U1 Regulator_Switching:TPS5430DDA TPS5430 Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.95x4.9mm_Mask2.71x3.4mm
R1 R 1M 0603
R2 R 1M 0603
R3 R 1M 0603
R4 R 1M 0603
R6 R 1k 0603
C1 C 10µF 0603
C2 C "100 nF" 0603
R5 R 100 0603
+3V3: R1.1 R5.1
MID: R1.2 R2.1 C1.1
GND: R2.2 C1.2 C2.2 R4.2
F2: R5.2 C2.1
+5V: R3.1 R6.1
M2: R3.2 R4.1 R6.2
NC: U1.1 U1.2 U1.3 U1.4 U1.5 U1.6 U1.7 U1.8 U1.9
'''.replace('U1 Reg','#U1 Reg').replace('NC:','#NC:'),{"filters":{"MID":"0.03183±10%","F2":"15.9k±20%"},"nets":{"MID":"1.65±3%"},"loads":{"+3V3":0,"+5V":0}})
print(time.time()-t)
J(check_design(s)); J(worst_case(s)); J(check_voltages(s)); J(check_stress(s))
