import sys; sys.argv=['x','none']
from e1 import *
def show(t,s,**k):
    r=check_voltages(s,**k); print('==',t); J({a:r[a] for a in('nets','unknown','skipped','passed','violations')}|{'as':r.get('assumed_models')},900)
s=q({'R1':'330','D1':('Device:LED','red'),'R2':'1k'},{'+3V3':['R1.1','R2.1'],'A':['R1.2','D1.2'],'GND':['D1.1','R2.2']}); show('LED: A ~2.0',s)
s=q({'R1':'10k','Q1':('Transistor_FET:2N7002','2N7002'),'R2':'1k'},{'+5V':['R1.1','R2.1','Q1.1'],'OUT':['R1.2','Q1.3'],'GND':['Q1.2','R2.2']}); print([(p['number'],p['name']) for p in lib('Device:Q_NMOS')[1]])
show('NMOS on (G=5V, S=GND): OUT ~0',s,expect={'OUT':[0,.2]})
s=q({"R1":"10k","Q1":("Device:Q_NMOS","AO3400A"),"R2":"1k"},{"+5V":["R1.1","R2.1","Q1.G"],"OUT":["R1.2","Q1.D"],"GND":["Q1.S","R2.2"]}); show("generic NMOS on: OUT ~0",s)
s=q({'R1':'1k','D1':('Device:D_Zener','BZT52C5V1'),'R2':'10k'},{'+12V':['R1.1'],'OUT':['R1.2','D1.1','R2.1'],'GND':['D1.2','R2.2']}); show('zener 5.1: OUT ~5.1',s)
s=q({'R1':'1k','Q1':('Transistor_BJT:MMBT3904','MMBT3904'),'R2':'10k'},{'+5V':['R1.1','R2.1'],'OUT':['R1.2','Q1.3'],'B':['R2.2','Q1.1'],'GND':['Q1.2']}); print([(p['number'],p['name']) for p in lib('Transistor_BJT:MMBT3904')[1]]);show('NPN on: OUT ~0.1',s)
s=q({'R1':'10k','D1':('Device:D_Schottky','SS34'),'R2':'10k'},{'+5V':['D1.2'],'OUT':['D1.1','R1.1'],'GND':['R1.2']}); show('schottky: OUT ~4.8',s)
s=q({'R1':'10k','F1':('Device:Polyfuse','500mA'),'FB1':('Device:FerriteBead','600R'),'R2':'10k'},{'+5V':['F1.1'],'M':['F1.2','FB1.1','R1.1'],'OUT':['FB1.2','R2.1'],'GND':['R1.2','R2.2']}); show('fuse+bead: M,OUT=5',s)
s=q({'R1':'10k','SW1':('Switch:SW_Push','b'),'R2':'1k','C1':'100n'},{'+3V3':['R1.1','R2.1'],'OUT':['R1.2','SW1.1','C1.1'],'GND':['SW1.2','R2.2','C1.2']}); show('button',s)
