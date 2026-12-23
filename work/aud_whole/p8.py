import sys; sys.argv=['x','new']
exec(open('/w/p7.py').read().split('# supply select')[0])
C3=('Connector_Generic:Conn_01x03','IN','Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical')
N={'+3V3':['R1.1','J1.1'],'+12V':['R2.1','J1.2'],'GND':['J1.3','C1.2','C2.2','R3.2'],'VSEL':['R1.2','R2.2','C1.1','C2.1','R3.1']}
for n,r1,r2,q in (('a','10','10k',0),('b','0','10k',0),('c','10','10k',1),('d','0','10k',1)):
    s=V.schematic(fold(n),{'R1':r1,'R2':r2,'C1':'10u 6.3V','C2':'10u 6.3V','R3':'100','J1':C3},N)
    if q: dnp(s,'R2')
    x=CV.check_voltages(s); print(n,x.get('status'),x['nets'],x['unknown'],flush=True)
    if n=='d': print(open(s.replace('kicad_sch','kicad_sch')).read().count('dnp yes'))
