import sys,tempfile
from pathlib import Path
v=sys.argv[1]; sys.path[:0]=['/a/'+v,'/a/new/tests']
import _validation as V
from kicad_mcp.check_voltages import check_voltages
from kicad_mcp.design_check import check_board,check_design,_SECTIONS
W=Path(tempfile.mkdtemp()); n=[0]; H=V.HEADER2; ONLY=("voltages","worst_case","stress","erc","design")
def bd(name,parts,nets,it=None,nc=(),secs=("voltages",),edit=None):
    n[0]+=1; print('##',name,flush=True)
    try:
        s=V.schematic(W/str(n[0]),parts,nets,nc=nc)
        if edit: Path(s).write_text(edit(Path(s).read_text()))
        r=check_board(s,intent=it or {},skip=[k for k in _SECTIONS if k not in secs])
        for k in secs:
            x=r['sections'][k]; print('   ',k,x.get('status',x.get('passed')),'F',[f[:230] for f in x['failures']],'why',(x.get('why') or '')[:330],'W',[w[:170] for w in x['warnings'] if 'issues' not in w][:5])
    except Exception as e: print('   EXC',type(e).__name__,str(e)[:300],flush=True)
R33={"rails":{"+3V3":3.3}}; R5={"rails":{"+5V":5,"+3V3":3.3}}
which=sys.argv[2:]
if 'open' in which:
    bd('DRV2605L VDD/NC open + no-connect',{"U1":("Driver:DRV2605LDGS","DRV2605L"),"C1":"1u 16V","C2":"1u 16V"},{"+3V3":["U1.10" if 0 else "C1.1"],"GND":["C1.2","C2.2"]},R33) if 0 else None
    import subprocess
    BM={"SDA":["U1.3"],"SCL":["U1.4"],"CS":["U1.2"],"AD":["U1.5"]}; b=("Sensor:BME280","BME280")
    bd('VDD only on a decoupling capacitor',{"U1":b,"C1":"100n 16V"},{"+3V3":["U1.6"],"VDD_S":["U1.8","C1.1"],"GND":["U1.1","U1.7","C1.2"],**BM},R33,secs=("voltages","erc"))
    bd('two chips VDD on one dead label',{"U1":b,"U2":b},{"+3V3":["U1.6","U2.6"],"VSENS":["U1.8","U2.8"],"GND":["U1.1","U1.7","U2.1","U2.7"]},R33,secs=("voltages","erc"))
    bd('VDD on its own label VDD, nothing else',{"U1":b},{"+3V3":["U1.6"],"VDD":["U1.8"],"GND":["U1.1","U1.7"],**BM},R33,secs=("voltages","erc"))
    bd('custom symbol, VDD typed passive, nc',{"U1":b},{"+3V3":["U1.6"],"GND":["U1.1","U1.7"],**BM},R33,nc=("U1.8",),edit=lambda t:t.replace('(pin power_in line','(pin passive line'))
    bd('nc VDD through own module lib name MyParts, spare GND',{"U1":("RF_Module:ESP-12E","ESP-12E")},{"+3V3":["U1.8"],"GND":["U1.15"]},R33)
if 'given' in which:
    S3=("voltages","worst_case","stress")
    D=("Device:D_Schottky","SS34")
    bd('+5V -> Schottky -> VOUT connector, wanted 3.0..3.4 (is 4.6)',{"D1":D,"J1":H,"C1":"10u 25V"},{"+5V":["D1.2"],"VOUT":["D1.1","J1.1","C1.1"],"GND":["J1.2","C1.2"]},{**R5,"rails":{"+5V":5},"nets":{"VOUT":[3.0,3.4]}},secs=S3)
    bd('+5V -> D -> VOUT, R load, wanted 3.0..3.4',{"D1":D,"J1":H,"R1":"10k"},{"+5V":["D1.2"],"VOUT":["D1.1","J1.1","R1.1"],"GND":["J1.2","R1.2"]},{"rails":{"+5V":5},"nets":{"VOUT":[3.0,3.4]}},secs=S3)
    m=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6")
    bd('MCU pin -> 1k -> connector, wanted 4.5..5.5 (drives 3.3)',{"U1":m,"R1":"1k","J1":H,"C1":"100n 16V"},{"+3V3":["U1.24","U1.36","U1.48","U1.9","U1.1","C1.1"],"GND":["U1.23","U1.35","U1.47","U1.8","J1.2","C1.2"],"IO":["U1.10","R1.1"],"OUT":["R1.2","J1.1"]},{**R33,"nets":{"OUT":[4.5,5.5]}},secs=S3)
    q=("Transistor_FET:AO3401A","AO3401A")
    bd('high-side FET -> VOUT connector, wanted 1..2',{"Q1":q,"J1":H,"C1":"10u 25V","R1":"10k"},{"+5V":["Q1.2","R1.1"],"G":["Q1.1","R1.2"],"VOUT":["Q1.3","J1.1","C1.1"],"GND":["J1.2","C1.2"]},{"rails":{"+5V":5},"nets":{"VOUT":[1,2]}},secs=S3)
    bd('USB VBUS 4.5..5.5 connector, fuse, LDO 3V3',{"J1":H,"F1":("Device:Fuse","500mA"),"C1":"10u 16V","U1":("Regulator_Linear:AMS1117-3.3","AMS1117-3.3")},{"VBUS":["J1.1","F1.1"],"VF":["F1.2","C1.1","U1.3"],"GND":["J1.2","C1.2","U1.1"],"+3V3":["U1.2"]},{**R33,"nets":{"VBUS":[4.5,5.5]}},secs=S3)
    bd('resistor behind connector input, 0..24 over 0603',{"J1":H,"R1":("Device:R","1k","Resistor_SMD:R_0603_1608Metric"),"R2":"1k"},{"IN":["J1.1","R1.1"],"M":["R1.2","R2.1"],"GND":["R2.2","J1.2"]},{"nets":{"IN":[0,24],"M":[0,3.3]}},secs=S3)
if 'i2c' in which:
    E=("Memory_EEPROM:24LC02","24LC02"); PU={"R1":"4.7k","R2":"4.7k"}; B={"+3V3":["R1.1","R2.1","U1.8"],"GND":["U1.4"]}
    d=("design",)
    bd('PCA9306, sides named',{"U1":E,**PU,"U2":("Interface:PCA9306","PCA9306")},{**B,"SCL_3V3":["R1.2","U1.6","U2.3"],"SDA_3V3":["R2.2","U1.5","U2.4"],"SDA_5V":["U2.5"],"SCL_5V":["U2.6"],"GND":["U1.4","U2.1"]},secs=d)
    bd('swapped behind BSS138 level shifter, neutral far names',{"U1":E,**PU},{**B,"DAT_HV":["R1.2","U1.6"],"CLK_HV":["R2.2","U1.5"]},secs=d)
    bd('swapped, nets I2C_CLK / I2C_DAT',{"U1":E,**PU},{**B,"I2C_CLK":["R1.2","U1.5"],"I2C_DAT":["R2.2","U1.6"]},secs=d)
    bd('swapped, nets SCL1_M / SDA1_M',{"U1":E,**PU},{**B,"SCL1_M":["R1.2","U1.5"],"SDA1_M":["R2.2","U1.6"]},secs=d)
    bd('swapped, nets SENSOR_SCLK/SENSOR_SDATA',{"U1":E,**PU},{**B,"SENSOR_SCLK":["R1.2","U1.5"],"SENSOR_SDATA":["R2.2","U1.6"]},secs=d)
    bd('SPI chip SDI/SCK on nets SDI.. and SDA display',{"U1":("Sensor:BME280","BME280")},{"LCD_SDA":["U1.3"],"LCD_SCL":["U1.4"],"+3V3":["U1.6","U1.8"],"GND":["U1.1","U1.7"]},secs=d)
    bd('hub chip whose downstream bus swapped names: U2 SDA2 on net SCL',{"U1":E,**PU},{**B,"PB8/SCL":["R1.2","U1.6"],"PB9/SDA":["R2.2","U1.5"]},secs=d)
    bd('swapped, one line only wrong: both chip pins on SDA net? SCL chip on SDA',{"U1":E,**PU},{**B,"SCL":["R1.2"],"SDA":["R2.2","U1.6"],"X":["U1.5"]},secs=d)
    bd('swapped, DNP chip',{"U1":E,**PU},{**B,"SCL":["R1.2","U1.5"],"SDA":["R2.2","U1.6"]},secs=d,edit=lambda t:t.replace('(dnp no)','(dnp yes)'))
    bd('0R links cross-over option',{"U1":E,**PU,"R3":"0","R4":"0"},{**B,"SCL":["R1.2","R3.1"],"SDA":["R2.2","R4.1"],"N1":["R3.2","U1.6"],"N2":["R4.2","U1.5"]},secs=d)
print('END')
