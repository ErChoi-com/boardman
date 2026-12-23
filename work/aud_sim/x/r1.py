from r import *
src='''
#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/pwm.h"
#include "hardware/adc.h"
#include "hardware/irq.h"
#include "hardware/dma.h"
#include "hardware/pio.h"
#include "hardware/clocks.h"
#include "hardware/spi.h"
#include "hardware/watchdog.h"
#include "hardware/uart.h"
#include "hardware/structs/systick.h"
#include <math.h>
static volatile int txirq; static const char *m="irqtext"; 
static void txh(void){ txirq++; if(*m) uart_get_hw(uart1)->dr=*m++; else uart_get_hw(uart1)->imsc=0; }
static volatile uint32_t wr; static void wrap(void){pwm_clear_irq(3); wr++;}
int main(void){
  stdio_init_all();
  // 1. TX interrupt with nothing ever written to the FIFO
  uart_init(uart1,115200); gpio_set_function(4,GPIO_FUNC_UART);
  irq_set_exclusive_handler(UART1_IRQ,txh); irq_set_enabled(UART1_IRQ,true);
  uart_get_hw(uart1)->imsc=1<<5;
  sleep_ms(5);
  printf("txirq without priming: %d\\n",txirq);
  // 2. adc free running rate
  adc_init(); adc_gpio_init(26); adc_select_input(0);
  adc_fifo_setup(true,false,1,false,false); adc_set_clkdiv(4799); adc_run(true);
  uint32_t t=time_us_32(); for(int i=0;i<100;i++) adc_fifo_get_blocking(); t=time_us_32()-t; printf("adc 100 samples at 10k: %u us\\n",(unsigned)t);
  adc_run(false); adc_fifo_drain();
  adc_set_clkdiv(0); adc_run(true); t=time_us_32(); for(int i=0;i<1000;i++) adc_fifo_get_blocking(); t=time_us_32()-t; printf("adc 1000 samples at 500k: %u us\\n",(unsigned)t); adc_run(false);
  adc_fifo_drain();
  // 3 pwm wrap irq at 1 kHz
  gpio_set_function(6,GPIO_FUNC_PWM); pwm_config c=pwm_get_default_config(); pwm_config_set_clkdiv(&c,12.5f); pwm_config_set_wrap(&c,9999); 
  pwm_set_irq_enabled(3,true); irq_set_exclusive_handler(PWM_IRQ_WRAP,wrap); irq_set_enabled(PWM_IRQ_WRAP,true); pwm_init(3,&c,true); pwm_set_gpio_level(6,2500);
  sleep_ms(100); printf("wraps in 100 ms: %u\\n",(unsigned)wr);
  printf("ctr runs %d\\n",pwm_get_counter(3)!=pwm_get_counter(3));
  // 4 clocks
  printf("sys %u peri %u\\n",(unsigned)clock_get_hz(clk_sys),(unsigned)clock_get_hz(clk_peri));
  // freq counter

  // 5 busy loops: cycles by systick
  systick_hw->rvr=0xffffff; systick_hw->cvr=0; systick_hw->csr=5; uint32_t a=systick_hw->cvr; for(volatile int i=0;i<1000;i++); uint32_t b=systick_hw->cvr; printf("loop %u cycles\\n",(unsigned)(a-b));
  // 6 float
  volatile float f=1.5f,g=2.5f; volatile double d=1e-3; printf("f %d %d %d %.6f %.9g\\n",f<g,f>g,f==f,(double)sinf(g),d*3.0);
  volatile float nan_=0.0f/0.0f; printf("nan %d %d %d\\n", nan_<f, nan_>f, nan_==nan_);
  volatile int32_t iv=-7; volatile uint32_t uv=0; printf("div %d %d\\n",(int)(iv/2),(int)(iv%2));
  // 7 spi speed
  spi_init(spi0,1000000); uint8_t buf[100]; t=time_us_32(); spi_read_blocking(spi0,0,buf,100); t=time_us_32()-t; printf("spi 100 bytes %u us rx %d\\n",(unsigned)t,buf[0]);
  // 8 alarms/timer
  t=time_us_32(); sleep_us(1500); printf("sleep %u\\n",(unsigned)(time_us_32()-t));
  gpio_init(10); gpio_set_dir(10,true); for(int i=0;i<5;i++){gpio_put(10,1);busy_wait_us(100);gpio_put(10,0);busy_wait_us(300);}
  panic("dead %d",3);
}
'''
w=W(pico("r1",src)); w.set({},{"GPIO26":1.0}); w.run(1.0); print(w.txt); print("NOTES",w.notes); print("FAULTS",w.faults); print([ (round(t*1e6),l) for p,t,l in w.edges if p=="GPIO10"]); print(w.r["pins"]["GPIO6"]); w.close()
