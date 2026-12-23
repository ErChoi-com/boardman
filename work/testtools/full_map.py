# the full logic layer and planted mistakes, with the STM32F0's addresses given by hand (RM0091): GPIO, TIM3, ADC
import sys,tempfile,collections; exec(open(sys.argv[2]).read().split("sp=T._spec()")[0])
b={f"gpioPort{p}":("GPIOPort.STM32_GPIOPort",0x48000000+0x400*i) for i,p in enumerate("ABCDEF")}
b.update(timer3=("Timers.STM32_Timer",0x40000400),adc=("Analog.STM32F0_ADC",0x40012400)); F.FW.renode_bases=lambda c:b
r,_=F.logic_layer(T._spec(),None,seeds=range(30)); print(collections.Counter(x["passed"] for x in r)); print([x for x in r if x["passed"] is not True])
T.test_logic_layer_catches_each_planted_mistake(tempfile.mkdtemp()); print("all",len(T.LOGIC_MUTANTS),"planted mistakes caught")
