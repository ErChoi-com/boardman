from common import *
nets={"PA8":"PW1","PA6":"PW3","PA0":"AIN","PA9":"TXD","PA10":"RXD","PB0":"X","PB3":"INP","PB4":"ODP","PB6":"SCL"}
sch=board("f0","MCU_ST_STM32F0:STM32F072C8Tx","STM32F072C8T6",nets)
P=pins("f0","STM32F072C8T6",{"PA8":"TIM1_CH1","PA6":"TIM3_CH1","PA0":"ADC_IN0","PA9":"USART1_TX","PA10":"USART1_RX","PB0":"GPIO_Output","PB3":"GPIO_Input","PB4":"GPIO_Output"},8000000)
RCC='R(0x40021014)|=3u<<17;R(0x40021018)|=1u<<14|1u<<11|1u<<9;R(0x4002101C)|=2;'
AF='R(0x48000020)=1u<<24;R(0x48000024)=0x112;R(0x48000000)=(R(0x48000000)&~(3u<<12|15u<<18|3u<<16|3u))|2u<<12|10u<<18|2u<<16|3;'
CASES={
 "tim1_noMOE":RCC+AF+"R(0x40012C2C)=999;R(0x40012C34)=250;R(0x40012C18)=0x68;R(0x40012C20)=1;R(0x40012C00)=1;for(;;);",
 "tim1_MOE":RCC+AF+"R(0x40012C2C)=999;R(0x40012C34)=250;R(0x40012C18)=0x68;R(0x40012C20)=1;R(0x40012C44)=0x8000;R(0x40012C00)=1;for(;;);",
 "tim3_center":RCC+AF+"R(0x4000042C)=1000;R(0x40000434)=250;R(0x40000418)=0x68;R(0x40000420)=1;R(0x40000400)=0x21;for(;;);",
 "tim3_1ms":RCC+AF+"R(0x40000428)=7;R(0x4000042C)=999;R(0x40000434)=250;R(0x40000418)=0x68;R(0x40000420)=1;R(0x40000414)=1;R(0x40000400)=1;R(0x48000400)=1;for(;;){while(!(R(0x40000410)&1));R(0x40000410)=0;R(0x48000414)^=1;}",
}
for n,s in CASES.items():
    e=arm(n,HEAD+"void st(void){}void main_(void){"+s+"}")
    b=B.make_bench(sch,e,P,mips=48)
    try:
        s=b.run(.05); print("==",n,{p:{k:v for k,v in s["pins"][p].items() if k in("mode","timer","duty","level")} for p in("PA8","PA6","PB0")},"ev",len(b.led_events),s["errors"],s["noticed"])
    finally: b.close()
