from h import *
import re,time,signal
import test_board_e2e as T
from kicad_mcp.design_check import check_board
BASE=(T.DATA/'board.net').read_text()
def R(*subs):
    def f(t):
        for a,b in subs:
            n=len(re.findall(a,t,re.M)); assert n>=1,(a,n); t=re.sub(a,b,t,flags=re.M)
        return t
    return f
def nc(p): return (r'^NC: J1\.SBU1',f'NC: {p} J1.SBU1')
F={
'0 none':(R(),{}),
'1 i2c swapped':(R((r'U1\.PB6 U3\.SCK','U1.PB6 U3.SDI'),(r'U1\.PB7 U3\.SDI','U1.PB7 U3.SCK')),{}),
'2 no i2c pullups':(R((r'^R8-R9.*\n',''),(r' R8\.1 R9\.1',''),(r' R8\.2',''),(r' R9\.2','')),{}),
'3 no decoupling':(R((r'^C3-C6.*\n',''),(r'^C7 .*\n',''),(r'^C8-C9','C8'),(r'^\+3V3~GND.*','+3V3~GND: C2')),{}),
'4 uart tx-tx':(R((r'^J2 ','U4 Interface_USB:CH340C CH340C Package_SO:SOIC-16_3.9x9.9mm_P1.27mm\nJ2 '),(r'U1\.PA9 J2','U1.PA9 U4.TXD J2'),(r'U1\.PA10 J2','U1.PA10 U4.RXD J2'),(r'U2\.VOUT','U2.VOUT U4.VCC U4.V3'),(r'^GND: ','GND: U4.GND '),nc('U4.UD+ U4.UD- U4.9 U4.10 U4.11 U4.12 U4.13 U4.14 U4.15 U4.7 U4.8')),{}),
'5 led reversed':(R((r'D1\.K','D1.X'),(r'D1\.A ','D1.K '),(r'D1\.X','D1.A')),{}),
'6 led no resistor':(R((r'^R10 .*\n',''),(r' R10\.1',' D1.A'),(r'^LED_A.*\n','')),{}),
'7 ldo in/out swapped':(R((r'U2\.VIN','U2.X'),(r'U2\.VOUT','U2.VIN'),(r'U2\.X','U2.VOUT')),{}),
'8 ldo EN to gnd':(R((r' U2\.EN',''),(r'^GND: ','GND: U2.EN ')),{}),
'9 ldo gnd open':(R((r' U2\.GND',''),nc('U2.GND')),{}),
'10 boot0 high':(R((r'BOOT0: U1\.BOOT0 R6\.1','BOOT0: U1.BOOT0 R6.1'),(r' R6\.2',''),(r'U2\.VOUT','U2.VOUT R6.2')),{}),
'12 usb d+/d- swapped':(R((r'J1\.D\+','J1.X'),(r'J1\.D-','J1.D+'),(r'J1\.X','J1.D-')),{}),
'13 no CC resistors':(R((r'^R1-R2.*\n',''),(r'^CC1~GND.*\n',''),(r'^CC2~GND.*\n',''),(r'^CC1: .*\n',''),(r'^CC2: .*\n',''),nc('J1.CC1 J1.CC2')),{}),
'14 vdda open':(R((r' U1\.VDDA',''),nc('U1.VDDA')),{}),
'15 cap 4V on vbus':(R((r'^C1-C2 (.*)Voltage=50V',r'C1-C2 \1Voltage=4V')),{}),
'18 i2c pulled to 5V':(R((r' R8\.1 R9\.1',''),(r'U2\.VIN','U2.VIN R8.1 R9.1')),{}),
'19 ldo load 0.55A':(R(),{'loads':{'+3V3':0.55}}),
'20 electrolytic reversed':(R((r'^C1-C2 C 1u 0603','C1 CP 100u Capacitor_SMD:CP_Elec_6.3x5.4 Voltage=16V\nC2 C 1u 0603'),(r'^VBUS~GND: C1','GND~VBUS: C1')),{}),
'21 sensor on 5V':(R((r'U3\.VDD U3\.VDDIO U3\.CSB',''),(r'U2\.VIN','U2.VIN U3.VDD U3.VDDIO U3.CSB')),{}),
'22 one VSS open':(R((r'U1\.VSS ','U1.23 U1.35 '),nc('U1.47')),{}),
'23 wrong footprint ldo':(R((r'AP2112K-3\.3 SOT23-5','AP2112K-3.3 SOT23')),{}),
'24 nrst grounded':(R((r' R7\.2',' R7.2'),(r'SW1\.1','SW1.1'),(r'^NRST: .*\n','' ),(r'^NRST~GND: C8\n',''),(r'^GND: ','GND: U1.NRST SW1.1 C8.1 C8.2 R7.2 ')),{}),
'25 pullups 100k fast':(R((r'^R8-R9 R 4\.7k','R8-R9 R 100k')),{}),
}
def run(name,skip=('drawing','pcb','copper')):
    f,add=F[name]; d=ROOT/re.sub(r'\W+','_',name)
    t0=time.time()
    try: r=design_from_netlist(str(d),'t',f(BASE),pcb=False)
    except ValueError as e: return {'EXC':str(e)[:600]}
    ip=d/'intent.json'; it=json.loads(ip.read_text()); it.update(T.INTENT_ADD); it.update(add); ip.write_text(json.dumps(it))
    c=check_board(str(d/'t.kicad_sch'),skip=list(skip))
    return {'erc':r.get('erc'),'passed':c['passed'],'f':sorted(c['failures']),'w':sorted(f'{n}: {w}' for n,s in c['sections'].items() for w in s['warnings']),'t':time.time()-t0}
if __name__=='__main__':
    base=None
    for n in F:
        if len(sys.argv)>1 and n.split()[0] not in sys.argv[1:] and n!='0 none': continue
        r=run(n)
        if 'EXC' in r: print('=====',n,r['EXC'],flush=True); continue
        if base is None: base=r; print('BASE',json.dumps(r,indent=1,ensure_ascii=False),flush=True); continue
        print('=====',n,'passed',r['passed'],r['erc'],'%.0fs'%r['t'])
        for k in 'fw':
            for x in r[k]:
                if x not in base[k]: print('  +'+k,x[:300])
            for x in base[k]:
                if x not in r[k]: print('  -'+k,x[:120])
        sys.stdout.flush()
