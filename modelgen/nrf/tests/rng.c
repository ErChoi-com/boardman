/* RNG (PS 6.21): times, the short, STOP, VALUE. What it gives is random: only its form is checked. */
#define WORDS(X) \
    X(RESET_REGS) X(CONFIG_RD) X(SHORTS_RD) X(NOT_STARTED) X(FIRST_RAW) X(FIRST_LATER_THAN_NEXT) X(PER_BYTE_RAW) X(PER_BYTE_BC) X(BC_SLOWER) \
    X(CONTINUOUS) X(STOP_ENDS) X(STOP_EARLY) X(SHORT_ONE) X(SHORT_TWICE) X(VALUE_8BIT) X(VALUE_OR) X(VALUE_AND) X(VALUE_KINDS) X(VALUE_OVERWRITTEN) \
    X(VALUE_HELD) X(EVENT_CLEARS) X(IRQ_OFF) X(IRQ_ON) X(PPI_START) X(PPI_STOP) X(START_TWICE)
#include "nrf_test.h"
#define TIMER2 0x4000A000u
#define TIMER3 0x4001A000u
#define TIMER4 0x4001B000u
#define PPI    0x4001F000u
#define GO(a)   (R32(a) = 1u)                                   /* start a task */
#define SYNC()  __asm volatile("dsb")
static inline uint32_t ev(uint32_t a) { return R32(a); }
static inline void clr(uint32_t a) { R32(a) = 0; (void)R32(a); SYNC(); }   /* clear an event and read it back (PS 6.1: up to 4 CPU cycles) */
/* PPI */
static inline void wire(uint32_t ch, uint32_t event, uint32_t task)
{ R32(PPI + 0x510 + 8 * ch) = event; R32(PPI + 0x514 + 8 * ch) = task; R32(PPI + 0x504) = 1u << ch; }
static inline void wire2(uint32_t ch, uint32_t task2) { R32(PPI + 0x910 + 4 * ch) = task2; }   /* FORK[ch].TEP */
static inline void unwire(void) { R32(PPI + 0x508) = 0xFFFFFFFFu; for (uint32_t i = 0; i < 20; i++) R32(PPI + 0x910 + 4 * i) = 0; }
/* TIMER4 is the stopwatch: 32 bit, 16 MHz, never stopped. CC[5] belongs to now(), CC[0..4] take captures over PPI. */
#define CAP(n)  (TIMER4 + 0x040 + 4 * (n))
#define CAPV(n) R32(TIMER4 + 0x540 + 4 * (n))
static inline void watch_on(void)
{ R32(TIMER4 + 0x508) = 3; R32(TIMER4 + 0x510) = 0; GO(TIMER4 + 0x00C); GO(TIMER4); }
static inline uint32_t now(void) { GO(CAP(5)); SYNC(); return CAPV(5); }
static inline void us(uint32_t n) { uint32_t t = now(); WAIT(now() - t >= 16u * n); }
#define CLOCK  0x40000000u
static inline void xtal_on(void) { clr(CLOCK + 0x100); GO(CLOCK); WAIT(ev(CLOCK + 0x100)); }
/* TIMER3 as an event counter: PPI links end in EVCOUNT. */
#define EVCOUNT (TIMER3 + 0x008)
static inline void counter_on(void)
{ GO(TIMER3 + 0x004); R32(TIMER3 + 0x504) = 2; R32(TIMER3 + 0x508) = 3; R32(TIMER3 + 0x200) = 0; GO(TIMER3 + 0x00C); GO(TIMER3); }
static inline uint32_t counted(void) { GO(TIMER3 + 0x054); SYNC(); return R32(TIMER3 + 0x554); }
#define RNG     0x4000D000u
#define EGU0    0x40014000u
#define START() GO(RNG + 0x000)
#define STOP()  GO(RNG + 0x004)
#define VALRDY  (RNG + 0x100)
#define SHORTS  R32(RNG + 0x200)
#define CONFIG  R32(RNG + 0x504)
#define VALUE   R32(RNG + 0x508)
#define CC3(n)  R32(TIMER3 + 0x540 + 4 * (n))     /* compares of the event counter */
#define CMP3(n) (TIMER3 + 0x140 + 4 * (n))
#define BYTES 64u

static uint32_t first, per_byte;
/* first = START to the first VALRDY, per_byte = mean of the next 64, in 16 MHz ticks, both by PPI */
static void timed(uint32_t config)
{
    CONFIG = config; SHORTS = 0; counter_on(); CC3(0) = 1; CC3(1) = 1 + BYTES; clr(CMP3(1));
    wire(0, VALRDY, EVCOUNT); wire(1, CMP3(0), CAP(0)); wire(2, CMP3(1), CAP(1)); wire(3, EGU0 + 0x100, RNG); wire2(3, CAP(2));
    GO(EGU0); WAIT(ev(CMP3(1))); STOP(); us(300); unwire();
    first = CAPV(0) - CAPV(2); per_byte = (CAPV(1) - CAPV(0)) / BYTES;
}
static uint32_t one(void) { clr(VALRDY); START(); WAIT(ev(VALRDY)); return VALUE; }       /* with the short on */

int main(void)
{
    uint32_t i, k, a, b, high, raw, kinds[8];
    W(RESET_REGS) = ev(VALRDY) | SHORTS | R32(RNG + 0x304) | CONFIG | VALUE;
    watch_on(); counter_on(); xtal_on();
    CONFIG = 1; W(CONFIG_RD) = CONFIG; CONFIG = 0; SHORTS = 1; W(SHORTS_RD) = SHORTS; SHORTS = 0;
    wire(0, VALRDY, EVCOUNT); us(1000); W(NOT_STARTED) = counted(); unwire();

    timed(0); raw = per_byte; W(FIRST_RAW) = first; W(PER_BYTE_RAW) = raw; W(FIRST_LATER_THAN_NEXT) = first > raw;
    timed(1); W(PER_BYTE_BC) = per_byte; W(BC_SLOWER) = per_byte > raw;

    CONFIG = 1; counter_on(); wire(0, VALRDY, EVCOUNT); START(); us(4000); STOP(); us(200); W(CONTINUOUS) = counted();
    counter_on(); us(1000); W(STOP_ENDS) = counted();
    CONFIG = 0; START(); us(20); STOP(); us(1000); W(STOP_EARLY) = counted();
    SHORTS = 1; counter_on(); START(); us(2000); W(SHORT_ONE) = counted(); START(); us(2000); W(SHORT_TWICE) = counted();
    counter_on(); START(); us(64); START(); us(1000); W(START_TWICE) = counted(); unwire();

    /* the values, one START each */
    CONFIG = 1; for (i = 0; i < 8; i++) kinds[i] = 0;
    for (high = 0, a = 0, b = 0xFF, i = 0; i < 128; i++) { k = one(); high |= k & ~0xFFu; a |= k; b &= k; k &= 0xFF; kinds[k / 32] |= 1u << (k % 32); }
    W(VALUE_8BIT) = high; W(VALUE_OR) = a; W(VALUE_AND) = b;
    for (k = 0, i = 0; i < 256; i++) k += (kinds[i / 32] >> (i % 32)) & 1u;
    W(VALUE_KINDS) = k;
    us(200); a = VALUE; b = 1; for (i = 0; i < 20; i++) { us(20); if (VALUE != a) b = 0; }
    W(VALUE_HELD) = b;
    SHORTS = 0; clr(VALRDY); START(); WAIT(ev(VALRDY)); a = VALUE; b = 0; for (i = 0; i < 20; i++) { us(500); if (VALUE != a) b = 1; }
    W(VALUE_OVERWRITTEN) = b; STOP(); us(300);

    /* event, mask, interrupt 13 (pending bit, no handler) */
    SHORTS = 1; irq_unpend(13); (void)one(); us(5); W(IRQ_OFF) = irq_pending(13); R32(RNG + 0x304) = 1; us(1); W(IRQ_ON) = irq_pending(13);
    R32(RNG + 0x308) = 1; clr(VALRDY); W(EVENT_CLEARS) = ev(VALRDY); irq_unpend(13);

    counter_on(); wire(0, VALRDY, EVCOUNT); wire(1, EGU0 + 0x100, RNG); GO(EGU0); us(1500); W(PPI_START) = counted();
    SHORTS = 0; counter_on(); CC3(0) = 3; clr(CMP3(0)); wire(2, CMP3(0), RNG + 0x004); GO(EGU0); us(3000); W(PPI_STOP) = counted();
    done();
    return 0;
}
