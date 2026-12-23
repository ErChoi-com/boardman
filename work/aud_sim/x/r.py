from common import *
from kicad_mcp import fwsim
LIBS="pico_stdlib hardware_pwm hardware_adc hardware_dma hardware_pio hardware_spi hardware_i2c hardware_uart hardware_watchdog hardware_timer hardware_irq hardware_clocks pico_multicore pico_unique_id hardware_rtc hardware_flash hardware_interp hardware_exception hardware_xosc hardware_sleep".replace(" hardware_sleep","").split()
def pico(name, src, extra="", libs=LIBS):
    d=D/name; d.mkdir(); (d/"m.c").write_text(src)
    (d/"CMakeLists.txt").write_text(f'''cmake_minimum_required(VERSION 3.13)
include($ENV{{PICO_SDK_PATH}}/external/pico_sdk_import.cmake)
project(m C CXX ASM)
pico_sdk_init()
add_executable(m m.c)
target_include_directories(m PRIVATE ${{CMAKE_CURRENT_LIST_DIR}})
target_link_libraries(m {" ".join(libs)})
{extra}
''')
    for c in (["cmake","-S",d,"-B",d/"b","-G","Ninja","-DPICO_BOARD=pico","-DPICO_NO_PICOTOOL=1"],["ninja","-j3","-C",d/"b"]):
        r=subprocess.run([str(x) for x in c],capture_output=True,text=True)
        if r.returncode: print((r.stdout+r.stderr)[-3000:]); raise SystemExit(1)
    return str(d/"b"/"m.elf")
class W:
    def __init__(s, elf, pins=range(30), pulls={}, chip="rp2040", names=None, **kw):
        s.w=fwsim.Worker(chip,elf,**({"osc_hz":12e6,"avcc":3.3,"aref":None,"pins":names or [f"GPIO{i}" for i in pins],"pulls":pulls}|kw)); s.txt="";s.notes=[];s.faults=[];s.edges=[]
    def run(s,t,step=.01):
        while t>1e-9:
            d=min(t,step); r=s.w.run(d); t-=d
            for k,v in r["uart"].items(): s.txt+=bytes(v).decode("latin1")
            s.notes+=r["notes"]; s.faults+=r["faults"]; s.edges+=r["edges"]
        s.r=r; return r
    def uart(s,b,n="uart0"): s.w.call({"op":"uart","name":n,"bytes":list(b)})
    def set(s,pins={},volts={}): s.w.call({"op":"set","pins":pins,"volts":volts})
    def close(s): s.w.close()
