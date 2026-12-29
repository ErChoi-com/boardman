#include <stdint.h>
extern uint32_t _estack, _sidata, _sdata, _edata, _sbss, _ebss;
int main(void);
void start_c(void);
void SysTick_Handler(void);
void USART1_IRQHandler(void);
void UART5_IRQHandler(void);
__attribute__((naked)) void Reset_Handler(void)      /* the floating point unit first: the compiler uses it from the first line of C on */
{
    __asm__("ldr r0, =0xE000ED88\n ldr r1, [r0]\n orr r1, r1, #0xF00000\n str r1, [r0]\n dsb\n isb\n b start_c");
}
void start_c(void)
{
    uint32_t *s = &_sidata, *d = &_sdata;
    while (d < &_edata) *d++ = *s++;
    for (d = &_sbss; d < &_ebss; ) *d++ = 0;
    main();
    for (;;) { }
}
void Default_Handler(void) { for (;;) { } }             /* the watchdog ends this, and the motors stop with it */
__attribute__((section(".isr_vector"), used))
const void *const vectors[16 + 82] = {
    [0] = &_estack, [1] = Reset_Handler, [2 ... 6] = Default_Handler, [11] = Default_Handler, [12] = Default_Handler, [14] = Default_Handler,
    [15] = SysTick_Handler, [16 ... 16 + 36] = Default_Handler, [16 + 37] = USART1_IRQHandler, [16 + 38 ... 16 + 52] = Default_Handler,
    [16 + 53] = UART5_IRQHandler, [16 + 54 ... 16 + 81] = Default_Handler,
};
__attribute__((used)) void *memset(void *d, int c, unsigned n) { uint8_t *p = d; while (n--) *p++ = (uint8_t)c; return d; }
__attribute__((used)) void *memcpy(void *d, const void *s, unsigned n) { uint8_t *p = d; const uint8_t *q = s; while (n--) *p++ = *q++; return d; }
