from common import *
sch=board("f0","MCU_ST_STM32F0:STM32F072C8Tx","STM32F072C8T6",{"PA9":"TXD","PA10":"RXD","PB0":"X"})
P=pins("f0","STM32F072C8T6",{"PA9":"USART1_TX","PA10":"USART1_RX","PB0":"GPIO_Output"},8000000)
U=HEAD+'''void st(void){}
static void init(void){R(0x40021014)|=1u<<17;R(0x40021018)|=1u<<14;R(0x48000024)=0x110;R(0x48000000)=(R(0x48000000)&~(15u<<18))|10u<<18;R(0x4001380C)=69;R(0x40013800)=13;}
static void put(char c){while(!(R(0x4001381C)&0x80));R(0x40013828)=c;}
'''
CASES={
 "udf":U+'void main_(void){init();put(65);__asm volatile("udf #0");put(66);for(;;);}',
 "unaligned_m0":U+'void main_(void){init();put(65);volatile uint32_t v=*(volatile uint32_t*)0x20000101;(void)v;put(66);for(;;);}',
 "nullfn":U+'void main_(void){init();put(65);((void(*)(void))0)();put(66);for(;;);}',
 "jump_ff":U+'void main_(void){init();put(65);((void(*)(void))0xFFFFFFFE)();put(66);for(;;);}',
 "armbit":U+'void main_(void){init();put(65);__asm volatile("ldr r0,=0x08000200\\nbx r0");put(66);for(;;);}',
 "ramend":U+'void main_(void){init();put(65);*(volatile uint32_t*)0x20008000=1;put(66);for(;;);}',
 "poll":U+'void main_(void){init();put(65);while(!(R(0x40007800+0x10)&1));put(66);for(;;);}',
}
for n,s in CASES.items():
    if len(sys.argv)>1 and n not in sys.argv[1:]: continue
    e=arm(n,s); t=time.time()
    r=F.run_firmware(sch,e,P,seconds=2.0 if n=="poll" else .1); print("==",n,round(time.time()-t,1),"s log",os.path.getsize(r["dir"]+"/renode.log")); show(r)
