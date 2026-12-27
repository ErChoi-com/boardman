/* A small firmware to debug (tests/test_renode_tools.py), for an STM32F407: counts milliseconds, prints "ready", then
 * answers each capital letter from USART1 with "got <c>", in small so that two of them on a line stop answering each
 * other; 'N' also computes the factorial of 5, 'F' faults on an undefined instruction, 'W' writes where nothing is. */
#include <stdint.h>

#define REG(a) (*(volatile uint32_t *)(a))
#define USART_SR REG(0x40011000)
#define USART_DR REG(0x40011004)
#define USART_CR1 REG(0x4001100C)

extern uint32_t _estack;
volatile uint32_t ticks;
volatile uint32_t answer;
volatile uint32_t load;     /* turns of a loop in each tick */
char last[8] = "none";

struct seen { uint32_t count; char c; } st;

static void put(char c) { while (!(USART_SR & 0x80)) { } USART_DR = (uint32_t)c; }
char said = 'g';     /* the first letter of an answer */

static void puts_(const char *s) { while (*s) put(*s++); }

__attribute__((noinline)) uint32_t fact(uint32_t n)
{
    if (n < 2)
        return 1;
    return n * fact(n - 1);
}

__attribute__((noinline)) void handle(char c)
{
    if (c < 'A' || c > 'Z')
        return;
    st.count++;
    st.c = c;
    if (c == 'N')
        answer = fact(5);
    else if (c == 'F')
        __asm volatile("udf #0");
    else if (c == 'W')
        for (uint32_t i = 0; i < 40; i++)
            REG(0xA1000000 + 4 * i) = i;
    put(said);
    puts_("ot ");
    put((char)(c + 32));
    puts_("\r\n");
}

int main(void)
{
    USART_CR1 = 0x200C;
    REG(0xE000E014) = 71999;    /* SysTick: every millisecond of Renode's 72 MHz */
    REG(0xE000E018) = 0;
    REG(0xE000E010) = 7;
    puts_("ready\r\n");
    for (;;)
        if (USART_SR & 0x20)
            handle((char)USART_DR);
}

__attribute__((noinline)) void spin(uint32_t n) { while (n--) __asm volatile("nop"); }
void SysTick_Handler(void)
{
    ticks++;
    if (load)
        spin(load);
}
void HardFault_Handler(void) { for (;;) { } }
void Reset_Handler(void) { main(); }

__attribute__((section(".vectors"), used)) void *const vectors[16] = {
    &_estack, (void *)Reset_Handler, 0, (void *)HardFault_Handler, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, (void *)SysTick_Handler};
