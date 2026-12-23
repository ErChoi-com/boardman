import sys,json,shutil,traceback;sys.path[:0]=['/w'];from pathlib import Path
import kicad_mcp;from kicad_mcp import firmware as F, schematic as SC;from kicad_mcp.project import create_project
W=Path('/tmp/q');D=Path('/s/aud_fab/fwm');n=0
def sch(lib,val):
    global n;n+=1;s=create_project(str(W/f'p{n}'),'b')['schematic'];SC.add_symbol(s,lib,101.6,101.6,ref='U1',value=val);return s
F1=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6");F0=("MCU_ST_STM32F0:STM32F072CBTx","STM32F072CBTx");F4=("MCU_ST_STM32F4:STM32F411CEUx","STM32F411CEUx")
def show(name,o): print('##',name,'\n  errors',o['errors'],'\n  nm',[x for x in o['not_modelled'] if '0x' in x or 'compared' in x or 'usually' in x],'\n  uart',{k:v[:80] for k,v in o['uart'].items()},'ran',o['ran_seconds'],flush=True)
for chip,name in ((F1,'f1pull'),(F1,'bbok'),(F1,'bbbad'),(F1,'bbsram'),(F1,'rst'),(F1,'sweep'),(F0,'contract'),(F0,'m0rst'),(F0,'pma'),(F0,'pmaend'),(F0,'usbr'),(F4,'rst')):
    try: show(chip[1]+' '+name,F.run_firmware(sch(*chip),str(D/f'{name}.elf'),seconds=0.05))
    except Exception as e: print('##',name,'EXC',e)
for a in (0x40000434,0x40023C00):
    s=sch(*F0);show(f'read input {a:x}',F.run_firmware(s,str(D/'contract.elf'),seconds=0.05,inputs=[{"at":0.02,"read":a}]))
for g in ('gp','gpbad'):
    shutil.copytree(D/g,W/g);b=next((W/g/'board').glob('*.kicad_sch'))
    o=F.run_firmware(str(b),str(W/g/'firmware/out/gamepad.elf'),str(W/g/'firmware'),seconds=0.3,inputs=[{"at":0.2,"press":"SW5"},{"at":0.25,"usb":"80"}])
    show(g,o);print('  all nm',o['not_modelled'],o['usb']['configured'],o['usb']['errors'])
import kicad_mcp.bench_worker as BW
def pins(m):
    f=W/'pins.json';f.write_text(json.dumps({"mcu":m,"pins":{"GPIO5":{"function":"GPIO_Output"}}}));return str(f)
real=BW.run_board
BW.run_board=lambda *a,**k:{'errors':['E'],'not_modelled':['limit'],'uart':{}}
for (lib,val),ms in {("MCU_RaspberryPi:RP2040","RP2040"):('RP2040','rp2040','Raspberry Pi Pico','pico','RP2350A','STM32F072CB','ATmega328P'),("MCU_Module:RaspberryPi_Pico","RaspberryPi_Pico"):('RP2040','pico','STM32F072CB','ATmega328P'),
  ("MCU_Microchip_ATmega:ATmega328P-A","ATmega328P-AU"):('ATmega328P','ATmega328PB','ATmega328 16MHz','ATmega328/P'),("MCU_Microchip_ATmega:ATmega328PB-A","ATmega328PB-AU"):('ATmega328P','ATmega328PB'),("MCU_Microchip_ATtiny:ATtiny85-20P","ATtiny85-20PU"):('ATtiny85 8MHz','ATtiny85V')}.items():
    try:s=sch(lib,val)
    except Exception as e: print(lib,'EXC',str(e)[:200]);continue
    for m in ms:
        try:r=F.run_firmware(s,str(D/'contract.elf'),pins(m),seconds=0.01);r=r['not_modelled'],r['errors']
        except Exception as e:r=type(e).__name__,str(e)[:260]
        print(val,'<-',m,r,flush=True)
