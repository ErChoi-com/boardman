import sys; sys.argv=['x','none']
from e1 import *
P=lib('Regulator_Linear:AP2112K-3.3')[1]
for f in ('FB1',):
    s=q({'FB1':('Device:FerriteBead','600R'),'U1':('Sensor:BME280','BME280'),'C1':'100n','R1':'100k'},{'+3V3':['FB1.1'],'VDDA':['FB1.2','U1.8','U1.6','U1.2','C1.1','R1.1'],'GND':['U1.1','U1.7','C1.2','R1.2']}); r=check_voltages(s); J({k:r[k] for k in('passed','nets','unknown','violations')})
    s=q({'FB1':('Device:FerriteBead','600R'),'U1':('Sensor:BME280','BME280'),'C1':'100n'},{'+3V3':['FB1.1'],'VDDA':['FB1.2','U1.8','U1.6','U1.2','C1.1'],'GND':['U1.1','U1.7','C1.2']}); r=check_voltages(s); J({k:r[k] for k in('passed','nets','unknown','violations')})
s=q({'U1':('Sensor:BME280','BME280')},{'+3V3':['U1.6'],'GND':['U1.1']},nc=['U1.8','U1.7','U1.2','U1.3','U1.4','U1.5']); r=check_voltages(s); J({k:r[k] for k in('passed','nets','unknown','violations','warnings')})
