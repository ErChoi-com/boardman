exec(open('fw1.py').read().split('n=[0]')[0].replace("R='/tmp/claude-0/s/507577342354/scratchpad/audit_tt'","import os; R=os.environ['R']"))
n=[0]; bases={**{f"gpioPort{p}": ("GPIOPort.STM32_GPIOPort", 0x48000000 + 0x400 * i) for i, p in enumerate("ABCDEF")}, "timer3": ("Timers.STM32_Timer", 0x40000400), "adc": ("Analog.STM32F0_ADC", 0x40012400)}
sp=spec(bases); sp['rules']=[{'text':'tw-rule: BTN_START => PA8 = 1','inputs':['SW10'],'output':'PA8','value':'1'}]
old='            if (++d->cnt[i] >= DEBOUNCE_SAMPLES)'
for tag,e in (('clean',[]),('button 1 without debounce',[('logic.c',old,old.replace('DEBOUNCE_SAMPLES','(i == 1u ? 1u : DEBOUNCE_SAMPLES)'))])):
    n[0]+=1; d=T._mutant(work,n[0],e); show(tag,F.logic_layer({**sp,'dir':d},None)[0],['reports follow','contract'])
