import sys,shutil,subprocess,struct,json,time
from pathlib import Path
W=Path("/tmp/claude-0/s/593797101788/scratchpad/wt"); sys.path[:0]=[str(W),str(W/"tests")]
import test_backends as T
from kicad_mcp import firmware as F
O=T._DIR
def run(chip,elf,**k):
    sch,pins=T._board(chip); t=time.time()
    try:
        r=F.run_firmware(sch,str(elf),pins,seconds=k.pop("seconds",0.06),out_dir=str(O/"o"),**k)
        return f"RAN uart={r['uart']!r} leds={len(r['leds'])} errors={[e[:170] for e in r['errors']][:3]} t={r['ran_seconds']}",r
    except Exception as e: return f"RAISED {type(e).__name__}: {str(e)[:230]}",None
if __name__=="__main__":
    for chip in sys.argv[1:] or T.CHIPS:
        good=Path(T._elf(chip)); b=good.read_bytes()
        phoff,=struct.unpack_from("<I",b,0x1c); phs,phn=struct.unpack_from("<HH",b,0x2a)
        ph=[struct.unpack_from("<5I",b,phoff+i*phs) for i in range(phn)]; loads=[p for p in ph if p[0]==1 and p[4]]
        end=max(p[1]+p[4] for p in loads); big=max(loads,key=lambda p:p[4])
        oc={"atmega328p":"avr-objcopy"}.get(chip,"arm-none-eabi-objcopy")
        v={"good":b,"empty":b"","ten bytes":b[:10],"header only":b[:52],"half the code":b[:big[1]+big[4]//2],"one byte short of the code":b[:end-1],
           "code whole, sections cut":b[:end],"text":b"hello world\n"*50}
        z=bytearray(b)
        for i,p in enumerate(ph): struct.pack_into("<I",z,phoff+i*phs+16,0)
        v["no code in it"]=bytes(z)
        z=bytearray(b)
        for i,p in enumerate(ph):
            if p[0]==1: struct.pack_into("<2I",z,phoff+i*phs+8,p[2]+0x4000,p[3]+0x4000)
        v["linked 16 KB up (bootloader)"]=bytes(z)
        z=bytearray(b); i=ph.index(big); struct.pack_into("<2I",z,phoff+i*phs+8,big[2]+0x1000000,big[3]+0x1000000); v["code beyond the flash"]=bytes(z)
        z=bytearray(b); z[big[1]:big[1]+big[4]]=b"\xff"*big[4]; v["erased flash"]=bytes(z)
        for f in ("ihex","binary"):
            p=O/f"x.{f}"; subprocess.run([oc,"-O",f,str(good),str(p)],check=True); v[f]=p.read_bytes()
        v["a PC program"]=Path("/bin/true").read_bytes()
        for o in T.CHIPS:
            if o!=chip: v[f"built for {o}"]=Path(T._elf(o)).read_bytes()
        for n,d in v.items():
            p=O/("fw.elf"); p.write_bytes(d); print(f"{chip:10} | {n:30} | {run(chip,p)[0]}",flush=True)
