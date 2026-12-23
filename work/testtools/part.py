import sys,json; exec(open(sys.argv[2]).read().split("sp=T._spec()")[0])
F.FW.renode_exe=lambda:"x"
def show(b,n=30):
    F.FW.renode_bases=lambda c:b; sp=T._spec(); r=F.logic_layer(sp,None,seeds=range(5))[0]
    print(len(r),{(x["passed"],x.get("missing",x.get("failure"))) for x in r}); print("  missing:",sp["missing"])
show({k:v for k,v in T.F072.items() if k!="gpioPortB"}); show({}); show({"gpioPortA":("GPIOPort.STM32F1GPIOPort",0x40010800)}); show({k:v for k,v in T.F072.items() if k!="timer3"})
