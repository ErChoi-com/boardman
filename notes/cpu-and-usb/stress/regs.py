src=open("/tmp/claude-0/s/593797101788/scratchpad/stress/fault.py").read().split("for c in ")[0]; exec(src)
for c in "HF":
    with T.Rig("stm32f072",elf) as r:
        r.run(.05); r.b.uart_write("usart1",[ord(c)]); r.run(.02); q=r.b._r
        print(q.cmd("cpu GetRegisters")[:600] if c=="H" else "")
        for n in range(13,60):
            try: print(c,n,q.cmd(f"cpu GetRegister {n}").strip().split("\n")[0][:60])
            except Exception: pass
