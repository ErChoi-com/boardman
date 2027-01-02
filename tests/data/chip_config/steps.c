/* Runs the block of StepCounter.cs by its interrupt and tells of it, and of the thermometer, on UART 0 (TXD P0.06). */
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(a))
#define STEPS 0x40030000u

static volatile uint32_t full;

static void steps_irq(void) { REG(STEPS + 0x100) = 0; (void)REG(STEPS + 0x100); full++; }
static void stop(void) { for (;;); }
extern uint32_t _estack;
void main_(void);
__attribute__((section(".vectors"), used)) void (*const vectors[16 + 49])(void) = { (void (*)(void))&_estack, main_, stop, stop, [16 + 48] = steps_irq };

static void put(char c) { REG(0x4000211C) = 0; REG(0x4000251C) = (uint8_t)c; while (!REG(0x4000211C)); }
static void say(const char *s, uint32_t n)
{
	char d[10];
	int i = 0;

	while (*s) put(*s++);
	do d[i++] = '0' + n % 10; while (n /= 10);
	while (i) put(d[--i]);
	put('\n');
}

void main_(void)
{
	full = 0;
	REG(0x4000250C) = 6, REG(0x40002524) = 0x01D7E000, REG(0x40002500) = 4, REG(0x40002008) = 1;       /* UART0: TXD, 115200, on, STARTTX */
	REG(0xE000E104) = 1 << (48 - 32);
	REG(STEPS + 0x508) = 50, REG(STEPS + 0x200) = 1, REG(STEPS + 0x304) = 1, REG(STEPS + 0x000) = 1;   /* LIMIT, FULL clears, interrupt, START */
	REG(0x40008504) = 0, REG(0x40008508) = 3, REG(0x40008510) = 4, REG(0x40008000) = 1;                /* TIMER0: 1 MHz, 32 bits */
	do REG(0x40008040) = 1; while (REG(0x40008540) < 10500);
	REG(STEPS + 0x004) = 1;
	say("full ", full);
	say("count ", REG(STEPS + 0x504));
	REG(0x4000C000) = 1;
	while (!REG(0x4000C100));
	say("temp/4 ", REG(0x4000C508));
	stop();
}
