import sys; sys.path.insert(0,'/a/wt3')
from kicad_mcp.stress import _dielectric as D
def k(v="10u 16V",fp="",lib="Device:C",**f): return D({"value":v,"footprint":fp,"lib":lib,"fields":f})
P="Device:C_Polarized"
for n,a in {
 'tantalum in Description, polarised':dict(lib=P,Description="Tantalum capacitor 10uF 16V"),
 'Description CAP TANT, LCSC':dict(lib=P,Description="CAP TANT 10UF 10% 16V 1206"),
 'Series/MPN TAJ':dict(v="TAJA106K016RNJ",lib=P),'Category Tantalum Capacitors':dict(lib=P,Category="Tantalum Capacitors"),
 'Capacitor Type':dict(lib=P,**{"Capacitor Type":"Tantalum"}),'capacitor_type':dict(lib=P,capacitor_type="tantalum"),'CapacitorType':dict(lib=P,CapacitorType="Tantalum"),
 'Type "Tantalum Polymer"':dict(lib=P,Type="Tantalum Polymer"),'Tantalum-Polymer value':dict(v="100u Tantalum-Polymer",lib=P),
 'fp CP_EIA own lib, polarised':dict(lib=P,fp="MyLib:CP_EIA-3216-18_Kemet-A"),'fp CP_EIA own lib, C':dict(fp="MyLib:CP_EIA-3216-18_Kemet-A"),
 'fp Capacitor_Tantalum_SMD':dict(lib=P,fp="Capacitor_Tantalum_SMD:CP_EIA-3528-21_Kemet-B"),
 'tantalums/TANTAL_':dict(v="10u TANTALE",lib=P),'niobium':dict(lib=P,Type="Niobium oxide"),
 'X5R in Description':dict(Description="10uF X5R",fp=""),'ceramic on polarised symbol, code in Description':dict(lib=P,Description="MLCC X5R 10uF",fp="Capacitor_SMD:C_0603_1608Metric"),
 'ceramic 0603 chip on polarised symbol':dict(lib=P,fp="Capacitor_SMD:C_0603_1608Metric"),
 'X5R glued 10uX5R':dict(v="10uF16VX5R",lib=P),'Temperature Coefficient X7R polarised':dict(lib=P,**{"Temperature Coefficient":"X7R"}),
 'Dielectric X7R(EIA)':dict(Dielectric="X7R(EIA)"),'X6S/X7T/X8L':dict(v="10u X8L"),'JB/CH':dict(Dielectric="JB"),
 'Dielectric film':dict(Dielectric="Polyester film"),'elec fp no lib':dict(fp="CP_Elec_6.3x7.7"),'C_Elec':dict(fp="Capacitor_SMD:C_Elec_6.3x7.7"),
 'Type field "Electrolytic Capacitors"':dict(Type="Electrolytic Capacitors"),'electrolytics':dict(v="100u Alu Elec"),'nonpolarised lib word CP in name':dict(lib="CP:C_X"),
 'Package Type tant':dict(Type="SMD tantalum",lib="Device:C"),'maker lib Samsung-Elec':dict(lib="Samsung_Elec:CL10A106",fp="Samsung_Elec:CL10"),'mfr in lib w chip fp':dict(lib="Murata_Elec:GRM",fp="Capacitor_SMD:C_0402_1005Metric"),
 'Cap Material':dict(**{"Material":"Aluminium Electrolytic"}),'lead-free Material':dict(Material="lead-free",fp="Capacitor_SMD:C_0402_1005Metric")}.items(): print(n,'->',k(**a))
