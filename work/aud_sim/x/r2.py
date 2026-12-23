from r import *
PIOS=''
prog='''
.program utx
.side_set 1 opt
    pull       side 1 [7]
    set x, 7   side 0 [7]
bl:
    out pins, 1
    jmp x-- bl   [6]
.program sq
.side_set 1
  set x, 3 side 1
l: jmp x-- l side 1 [2]
  nop side 0 [15]
.program addn
    pull
    mov x, ~osr
    pull
    mov y, osr
    jmp test
incr: jmp x-- test
test: jmp y-- incr
    mov isr, ~x
    push
.program wsb
.side_set 1
.wrap_target
bitloop:
    out x, 1       side 0 [2]
    jmp !x do_zero side 1 [1]
    jmp  bitloop   side 1 [4]
do_zero:
    nop            side 0 [4]
.wrap
.program rxp
.wrap_target
    wait 0 pin 0
    wait 1 pin 0
    in pins, 4
.wrap
.program irqp
    irq wait 0
    set pins, 1
    set pins, 0
'''
src='''
#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/pio.h"
#include "hardware/clocks.h"
#include "hardware/dma.h"
#include "hardware/i2c.h"
#include "hardware/watchdog.h"
#include "hardware/flash.h"
#include "hardware/sync.h"
#include "pico/unique_id.h"
#include "hardware/exception.h"
#include "a.pio.h"
static volatile int rxn; static char rb[64];
static void rxh(void){ while(uart_is_readable(uart0)) rb[rxn++&63]=uart_getc(uart0);}
int main(void){
  stdio_init_all();
  // uart tx on pin 6 9600
  uint o=pio_add_program(pio0,&utx_program); pio_sm_config c=utx_program_get_default_config(o);
  pio_sm_set_pins_with_mask(pio0,0,1u<<6,1u<<6); pio_sm_set_consecutive_pindirs(pio0,0,6,1,true); pio_gpio_init(pio0,6);
  sm_config_set_out_shift(&c,true,false,32); sm_config_set_out_pins(&c,6,1); sm_config_set_sideset_pins(&c,6); sm_config_set_fifo_join(&c,PIO_FIFO_JOIN_TX);
  sm_config_set_clkdiv(&c,(float)clock_get_hz(clk_sys)/(8*9600)); pio_sm_init(pio0,0,o,&c); pio_sm_set_enabled(pio0,0,true);
  pio_sm_put_blocking(pio0,0,0x55); pio_sm_put_blocking(pio0,0,0xA3);
  // square
  o=pio_add_program(pio0,&sq_program); c=sq_program_get_default_config(o); sm_config_set_sideset_pins(&c,7); pio_gpio_init(pio0,7); pio_sm_set_consecutive_pindirs(pio0,1,7,1,true); sm_config_set_clkdiv_int_frac(&c,125,128); pio_sm_init(pio0,1,o,&c); pio_sm_set_enabled(pio0,1,true);
  // addition
  o=pio_add_program(pio1,&addn_program); c=addn_program_get_default_config(o); pio_sm_init(pio1,0,o,&c); pio_sm_set_enabled(pio1,0,true);
  pio_sm_put_blocking(pio1,0,23); pio_sm_put_blocking(pio1,0,19); printf("add %u\\n",(unsigned)pio_sm_get_blocking(pio1,0));
  // ws2812 with autopull + dma
  o=pio_add_program(pio1,&wsb_program); c=wsb_program_get_default_config(o); sm_config_set_sideset_pins(&c,8); sm_config_set_out_shift(&c,false,true,24); sm_config_set_fifo_join(&c,PIO_FIFO_JOIN_TX);
  sm_config_set_clkdiv(&c,125e6f/(800000*10)); pio_gpio_init(pio1,8); pio_sm_set_consecutive_pindirs(pio1,1,8,1,true); pio_sm_init(pio1,1,o,&c); pio_sm_set_enabled(pio1,1,true);
  static uint32_t px[3]={0xA50F0100,0xFF000000,0x00FF0000}; int ch=dma_claim_unused_channel(true); dma_channel_config d=dma_channel_get_default_config(ch); channel_config_set_dreq(&d,pio_get_dreq(pio1,1,true)); dma_channel_configure(ch,&d,&pio1->txf[1],px,3,true);
  sleep_ms(2);
  // uart rx irq
  irq_set_exclusive_handler(UART0_IRQ,rxh); irq_set_enabled(UART0_IRQ,true); uart_set_irq_enables(uart0,true,false);
  while(rxn<5) tight_loop_contents(); printf("rx %d %.5s\\n",rxn,rb); uart_set_irq_enables(uart0,false,false);
  // i2c scan
  i2c_init(i2c0,100000); gpio_set_function(20,GPIO_FUNC_I2C); gpio_set_function(21,GPIO_FUNC_I2C); gpio_pull_up(20); gpio_pull_up(21);
  int found=0; uint8_t x; uint32_t t=time_us_32(); for(int a=8;a<0x78;a++) if(i2c_read_blocking(i2c0,a,&x,1,false)>=0) found++; printf("i2c found %d in %u us\\n",found,(unsigned)(time_us_32()-t));
  // flash
  pico_unique_board_id_t id; pico_get_unique_board_id(&id); printf("id %02x\\n",id.id[0]);
  uint32_t s=save_and_disable_interrupts(); flash_range_erase(0x1ff000,4096); static uint8_t pg[256]; for(int i=0;i<256;i++)pg[i]=i; flash_range_program(0x1ff000,pg,256); restore_interrupts(s);
  printf("flash %d %d\\n",*(uint8_t*)(XIP_BASE+0x1ff005),*(uint8_t*)(XIP_BASE+0x1ff105));
  printf("wdog %d\\n",watchdog_caused_reboot());
  if(watchdog_caused_reboot()) { printf("scratch %u\\n",(unsigned)watchdog_hw->scratch[0]); for(;;) __wfi(); }
  watchdog_hw->scratch[0]=77; watchdog_enable(100,1); t=time_us_32(); for(int i=0;i<5;i++){sleep_ms(50); watchdog_update();} printf("fed %u\\n",(unsigned)watchdog_get_count()); 
  for(;;){ sleep_ms(10); printf("%u ",(unsigned)(time_us_32()-t)/1000);}
}
'''
_p=pico
import r
def build():
    d=D/"r2"; 
    import pathlib
    # a.pio must exist first
    old=pathlib.Path.write_text
    def wt(self,*a,**k):
        if self.name=="m.c": (old(self.parent/"a.pio",prog),subprocess.run(["/w/tools/pioasm/pioasm","-o","c-sdk",str(self.parent/"a.pio"),str(self.parent/"a.pio.h")],check=True))
        return old(self,*a,**k)
    pathlib.Path.write_text=wt
    try: return pico("r2",src,PIOS)
    finally: pathlib.Path.write_text=old
w=W(build()); w.run(0.3); w.uart(b"hello"); w.run(1.5); print(w.txt); print("NOTES",w.notes); print("FAULTS",w.faults)
e6=[(t,l) for p,t,l in w.edges if p=="GPIO6"][:40]; b=1/9600
print("uart6",[(round((t-e6[1][0])/b,2),l) for t,l in e6][:24])
print("sq",w.r["pins"]["GPIO7"])
e8=[(t,l) for p,t,l in w.edges if p=="GPIO8"]
hi=[(round((e8[i+1][0]-e8[i][0])*1e9)) for i in range(len(e8)-1) if e8[i][1]==1]; print("ws",len(hi),hi[:30]); print("".join("1" if h>600 else "0" for h in hi))
w.close()
