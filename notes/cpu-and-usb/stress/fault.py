import sys; sys.argv=["x","stm32f072"]; sys.path.insert(0,"/tmp/claude-0/s/593797101788/scratchpad/stress")
src=open("/tmp/claude-0/s/593797101788/scratchpad/stress/behave.py").read().split("for chip in sys.argv")[0]
exec(src)
elf=T._build("stm32f072")
for c in "OFxHN":
    with T.Rig("stm32f072",elf) as r:
        r.run(.05); r.b._r.cmd("logLevel 0"); r.b.uart_write("usart1",[ord(c)]); s=r.run(.02)
        print(c, r.errors, [n for n in r.notes], r.b._r.logged[:3], r.b._r.warned[:3])
        for q in ("cpu PC","cpu SP","cpu IsHalted","cpu R 16","cpu GetRegister 25","sysbus ReadDoubleWord 0xE000ED04","sysbus ReadDoubleWord 0xE000ED24","cpu ExecutedInstructions"):
            try: print("   ",q,"=>",r.b._r.cmd(q).strip()[:120])
            except Exception as e: print("   ",q,"!!",str(e)[:120])
        if c=="x": print(r.b._r.cmd("cpu")[:9000])
        print("LOG",(r.dir/"renode.log").read_text(errors="replace")[-700:] if c in "Ox" else "")
