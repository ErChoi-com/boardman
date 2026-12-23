import sys,tempfile,traceback
from pathlib import Path
sys.path[:0]=['/a/wt','/a/wt/tests']
import _validation as V
from kicad_mcp.design_check import check_design
W=Path(tempfile.mkdtemp()); n=[0]
def go(name,parts,nets,intent=None,nc=(),only=('usb','i2c','filter','crystal'),dnp=()):
    n[0]+=1
    try:
        sch=V.schematic(W/str(n[0]),parts,nets,nc)
        if dnp:
            t=Path(sch).read_text()
            for r in dnp:
                i=t.index('(property "Reference" "%s"'%r); j=t.rindex('(dnp no)',0,i); t=t[:j]+'(dnp yes)'+t[j+8:]
            Path(sch).write_text(t)
        o=check_design(sch,intent or {})
    except Exception as e: print('##',name,'EXC',type(e).__name__,str(e)[:300]);return
    print('##',name,'| passed',o['passed'],o.get('status'))
    for f in o['findings']:
        if f['check'].startswith(only): print('   ','ok ' if f['ok'] else 'BAD',f['check'],f['part'],f['formula'][:110],f['value'])
    for x in o['needs']:
        if x['check'].startswith(only): print('    need',x['check'],x['part'],x['why'][:170])
C16=("Connector:USB_C_Receptacle_USB2.0_16P","USB-C"); M=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6")
G={"GND":["J1.A1","R1.2","R2.2","U1.8"],"+5V":["J1.A4"],"CC1":["J1.A5","R1.1"],"CC2":["J1.B5","R2.1"],"DP":["J1.A6","J1.B6","R3.1"],"DN":["J1.A7","J1.B7","R4.1"],"MDP":["R3.2","U1.33"],"MDN":["R4.2","U1.32"]}
P={"J1":C16,"U1":M,"R1":"5.1k","R2":"5.1k","R3":"22","R4":"22"}
def g(name,ch=None,pa=None,**k): go(name,{**P,**(pa or {})},{a:b for a,b in {**G,**(ch or {})}.items() if b},**k)
if __name__=='__main__':
    g('good')
    # hub names
    H=("Interface_USB:USB2514B_Bi","USB2514B")
    import re
    t=open('/usr/share/kicad/symbols/Interface_USB.kicad_sym').read()
    for s in re.split(r"\n\t\(symbol ",t):
        if s.startswith('"USB2514B_Bi'):
            HP=dict((a,b) for a,b in re.findall(r'\(name "([^"]*)".*?\(number "([^"]*)"',s,re.S)); print({a:b for a,b in HP.items() if 'USB' in a})
    vss=HP.get('VSS',HP.get('EP','37'))
    A=("Connector:USB_A","USB_A")
    for nm,(p_,q_) in (('right',('USBDP_DN1/PRT_DIS_P1','USBDM_DN1/PRT_DIS_M1')),('SWAPPED',('USBDM_DN1/PRT_DIS_M1','USBDP_DN1/PRT_DIS_P1'))):
        go('hub downstream '+nm,{"J1":A,"U1":H},{"+5V":["J1.1"],"GND":["J1.4","U1."+vss],"DP":["J1.3","U1."+HP[p_]],"DN":["J1.2","U1."+HP[q_]]},intent={"usb":{"pullup":"host"}})
    # stacked A
    A2=("Connector:USB_A_Stacked","USB2xA")
    t=open('/usr/share/kicad/symbols/Connector.kicad_sym').read()
    s=[s for s in re.split(r"\n\t\(symbol ",t) if s.startswith('"USB_A_Stacked"')][0]
    print(re.findall(r'\(name "([^"]*)".*?\(number "([^"]*)"',s,re.S))
    go('stacked A, port1 D+ to the chip D- and port 2 open',{"J1":A2,"U1":M},{"+5V":["J1.1"],"GND":["J1.4","U1.8"],"P1":["J1.3","U1.32"],"N1":["J1.2","U1.33"]})
    # ESD both
    E=("Power_Protection:USBLC6-2SC6","USBLC6-2SC6")
    g('ESD shunt',{"DP":["J1.A6","J1.B6","R3.1","D1.1"],"DN":["J1.A7","J1.B7","R4.1","D1.3"],"GND":G["GND"]+["D1.2"],"+5V":["J1.A4","D1.5"]},{"D1":E})
    g('ESD feed-through (nets on either side)',{"JP":["J1.A6","J1.B6","D1.1"],"JN":["J1.A7","J1.B7","D1.3"],"DP":["D1.6","R3.1"],"DN":["D1.4","R4.1"],"GND":G["GND"]+["D1.2"],"+5V":["J1.A4","D1.5"]},{"D1":E})
    g('CC DNP Rd',dnp=("R1",))
    g('CC Rd 5k1 + TVS',{"CC1":["J1.A5","R1.1","D1.2"],"GND":G["GND"]+["D1.1"]},{"R1":"5k1","D1":("Device:D_TVS","ESD9")})
    g('CC Rd "5.1k 1%" / 5,1k',pa={"R1":"5.1k 1%","R2":"5,1k"})
    g('CC Rd value bad',pa={"R1":"TBD"})
    g('CC Rd 51k',pa={"R1":"51k"})
    g('CC Rd via 0R to ground',{"CC1":["J1.A5","R1.1"],"GND":["J1.A1","R5.2","R2.2","U1.8"],"X":["R1.2","R5.1"]},{"R5":"0R"})
    g('CC two pins shared via two resistors',{"CC1":["J1.A5","J1.B5","R1.1","R2.1"],"CC2":None})
    g('CC1/CC2 shorted via 0R (one 5.1k)',{"CC1":["J1.A5","R1.1","R5.1"],"CC2":["J1.B5","R5.2"],"GND":["J1.A1","R1.2","U1.8"]},{"R5":"0R"})
    PD=("Interface_USB:FUSB302BMPX","FUSB302B")
    s=[s for s in re.split(r"\n\t\(symbol ",open('/usr/share/kicad/symbols/Interface_USB.kicad_sym').read()) if s.startswith('"FUSB302B')][0]
    print(re.findall(r'\(name "([^"]*)".*?\(number "([^"]*)"',s,re.S))
    g('source w Rp 56k to VBUS (named) & no MCU',{"CC1":["J1.A5","R1.1"],"CC2":["J1.B5","R2.1"],"VBUS":["J1.A4","R1.2","R2.2"],"+5V":None,"GND":["J1.A1","U1.8"]},{"R1":"56k","R2":"56k"})
    # DCP charger
    go('USB-A dedicated charger, D+ D- shorted with 200R none',{"J1":("Connector:USB_A","USB_A"),"R1":"10k","R2":"10k"},{"+5V":["J1.1","R1.1"],"GND":["J1.4","R2.2"],"DCP":["J1.2","J1.3","R1.2","R2.1"]})
    go('USB-A dedicated charger, plain short',{"J1":("Connector:USB_A","USB_A")},{"+5V":["J1.1"],"GND":["J1.4"],"DCP":["J1.2","J1.3"]})
    go('USB-A charger w/ divider Apple 2.4A',{"J1":("Connector:USB_A","USB_A"),"R1":"43k","R2":"51k","R3":"43k","R4":"51k"},{"+5V":["J1.1","R1.1","R3.1"],"GND":["J1.4","R2.2","R4.2"],"DP":["J1.3","R1.2","R2.1"],"DN":["J1.2","R3.2","R4.1"]})
    go('host USB-A w 15k pulldowns',{"J1":("Connector:USB_A","USB_A"),"U1":M,"R1":"15k","R2":"15k"},{"+5V":["J1.1"],"GND":["J1.4","U1.8","R1.2","R2.2"],"DP":["J1.3","U1.33","R1.1"],"DN":["J1.2","U1.32","R2.1"]},intent={"usb":{"pullup":"host"}})
    # connector named oddly
    g('swapped D+ D- at a hub-like')
    go('I2C with no pullups, nets SDA1/SCL1',{"U1":M,"J2":V.HEADER2},{"SDA1":["U1.43","J2.1"],"SCL1":["U1.42","J2.2"],"GND":["U1.8"]})
    go('I2C strap',{"U1":("Sensor:BME280","BME280"),"R1":"4.7k","R2":"4.7k"},{"+3V3":["R1.1","R2.1","U1.6","U1.8","U1.2"],"I2C_SCL":["R1.2","U1.4"],"I2C_SDA":["R2.2","U1.3"],"GND":["U1.1","U1.7","U1.5"]})
    go('I2C unreadable',{"U1":("Sensor:BME280","BME280"),"R1":"4k7?","R2":"4.7k"},{"+3V3":["R1.1","R2.1","U1.6","U1.8","U1.2"],"I2C_SCL":["R1.2","U1.4"],"I2C_SDA":["R2.2","U1.3"],"GND":["U1.1","U1.7","U1.5"]},intent={"i2c":{"I2C_SCL":{"mode":"fast","cb_pf":50}}})
    # value callers
    for r,c in (("1k","104"),("1k","0.1"),("1k","22"),("100n","100n"),("10uF","100n"),("1/4W","100n"),("10k","10k"),("1k","1M")):
        go('filter R %s C %s'%(r,c),{"R1":r,"C1":c,"R2":"10k","R3":"10k"},{"+3V3":["R2.1"],"IN":["R2.2","R3.1","R1.1"],"FILT":["R1.2","C1.1"],"GND":["C1.2","R3.2"]},intent={"filters":{"FILT":[1,1e6]}})
