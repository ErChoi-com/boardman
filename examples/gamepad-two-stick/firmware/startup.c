#include <stdint.h>
extern uint32_t _estack, _sidata, _sdata, _edata, _sbss, _ebss;
int main(void);
void SysTick_Handler(void);
void Reset_Handler(void)
{
    uint32_t *s = &_sidata, *d = &_sdata;
    while (d < &_edata) *d++ = *s++;
    for (d = &_sbss; d < &_ebss; ) *d++ = 0;
    main();
    for (;;) { }
}
void Default_Handler(void) { for (;;) { } }
__attribute__((section(".isr_vector"), used))
const void *vectors[48] = {
    &_estack, Reset_Handler, Default_Handler, Default_Handler,      /* SP, reset, NMI, HardFault */
    0, 0, 0, 0, 0, 0, 0, Default_Handler, 0, 0, Default_Handler,    /* SVC at 11, PendSV at 14 */
    SysTick_Handler,
};
/* the compiler may emit calls to these even with -ffreestanding */
__attribute__((used)) void *memset(void *d, int c, unsigned n) { uint8_t *p = d; while (n--) *p++ = (uint8_t)c; return d; }
__attribute__((used)) void *memcpy(void *d, const void *s, unsigned n) { uint8_t *p = d; const uint8_t *q = s; while (n--) *p++ = *q++; return d; }

