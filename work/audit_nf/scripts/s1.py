import sys,tempfile,re
from pathlib import Path
sys.path[:0]=['/a/wt6','/a/wt6/tests']
from kicad_mcp.stress import _dielectric as d
def k(v='10u 16V',lib='Device:C_Polarized',fp='',**f): return d({'value':v,'lib':lib,'footprint':fp,'fields':f})
A='Device:C_Polarized'
for name,a in {
 'C sym C_0805':k(lib='Device:C',fp='Capacitor_SMD:C_0805_2012Metric'),
 'CP_Elec':k(fp='Capacitor_SMD:CP_Elec_6.3x7.7'),'C_Elec? ':k(fp='x:C_Elec_6.3x7.7'),'CP_Radial':k(fp='Capacitor_THT:CP_Radial_D8.0mm_P3.50mm'),
 'C desc tant':k(Description='Tantalum capacitor 10uF'),'E own CP_EIA':k(fp='MyLib:CP_EIA-3216-18_Kemet-A'),'E with KiCad tantal lib':k(fp='Capacitor_Tantalum_SMD:CP_EIA-3216-18_Kemet-A'),
 'G Samsung_Elec':k(lib='Device:C',fp='Samsung_Elec:CL10'),'G2 Samsung_Elec C_0805':k(lib='Device:C',fp='Samsung_Elec:C_0805_2012'),
 'polymer':k(Type='Aluminum Polymer'),'Description only electrolytic':k(Description='CAP ALUM 100UF 20% 25V SMD'),
 'Dielectric field X7R':k(lib='Device:C',Dielectric='X7R'),'MPN T491 on CP_EIA':k(fp='x:CP_EIA-7343-31',MPN='T491D107K016AT'),
 'Type SMD':k(Type='SMD'),'film':k('100n 250V',lib='Device:C',Type='Film'),'tantalum cap on CP_Radial, value':k('10u 16V tant',fp='Capacitor_THT:CP_Radial_D5.0mm_P2.50mm'),
 'no datasheet':k(Datasheet='https://x/tantalum/abc.pdf',fp='Capacitor_SMD:CP_Elec_6.3x7.7'),
 'keywords':k(fp='Capacitor_SMD:CP_Elec_6.3x7.7',Description='Aluminum electrolytic, tantalum replacement')}.items(): print(name,'->',a)
