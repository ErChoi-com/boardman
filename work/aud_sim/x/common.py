import sys, os, json, time, subprocess, tempfile
from pathlib import Path
root=os.environ.get("ROOT","/w/new"); sys.path[:0]=[root, root+"/tests"]
import kicad_mcp
from kicad_mcp import firmware as F, schematic as SC, bench as B
from kicad_mcp.project import create_project
D=Path(tempfile.mkdtemp(prefix="aud-", dir="/tmp"))
def arm(name, src, cpu="cortex-m0", flash=0x08000000, extra=()):
    c=D/f"{name}.c"; c.write_text(src); o=D/f"{name}.elf"
    subprocess.run(["arm-none-eabi-gcc",f"-mcpu={cpu}","-mthumb","-O1","-nostdlib","-ffreestanding","-static",f"-Wl,--section-start=.vectors={flash:#x}",f"-Wl,-Ttext={flash+0x200:#x}","-Wl,-Tbss=0x20000000","-Wl,-evectors",*extra,str(c),"-o",str(o),"-lgcc"],check=True)
    return str(o)
HEAD='''#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
void main_(void); void hf(void){for(;;);} void st(void);
__attribute__((section(".vectors"),used)) void (*const vectors[64])(void)={(void(*)(void))0x20001000,main_,hf,hf,[15]=st};
'''
def board(name, lib, value, nets, parts=(), vcc="+3V3"):
    sch=create_project(str(D/name),"b")["schematic"]
    SC.add_symbol(sch,lib,120,100,ref="U1",value=value)
    import re
    done=set()
    for p in SC.get_symbol_pins(sch,"U1"):
        n=re.split(r"[/_-]",p["name"])[0]
        if p["name"].startswith(("VDD","VBAT","AVCC","VCC","IOVDD","ADC_AVDD","USB_VDD","VREG_VIN")): SC.connect_power(sch,p["pin"],vcc)
        elif p["name"].startswith(("VSS","GND","AGND","TESTEN")): SC.connect_power(sch,p["pin"],"GND")
        elif n in nets and n not in done: done.add(n); SC.label_pin(sch,p["pin"],nets[n])
    assert done==set(nets),(set(nets)-done)
    SC.add_symbol(sch,"Connector_Generic:Conn_01x%02d"%max(2,len(nets)),40,100,ref="J1",value="h")
    for i,n in enumerate(nets.values(),1): SC.label_pin(sch,f"J1.{i}",n)
    x=160
    for ref,l,v,w in parts:
        SC.add_symbol(sch,l,x,40,ref=ref,value=v); x+=20
        for i,n in enumerate(w,1): (SC.connect_power if n in("GND",vcc) else SC.label_pin)(sch,f"{ref}.{i}",n)
    return sch
def pins(name, mcu, m, hz=None):
    f=D/f"{name}.json"; f.write_text(json.dumps({"mcu":mcu,**({"sysclk_hz":hz} if hz else {}),"pins":{k:{"function":v} for k,v in m.items()}})); return str(f)
def show(r,*skip):
    print(json.dumps({k:v for k,v in r.items() if k not in ("dir","held",*skip)},default=str)[:3000])
