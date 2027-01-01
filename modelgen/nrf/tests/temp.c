/* TEMP (PS 6.28): one-shot measurement, its time, the form of the result, the coefficient registers. */
#define WORDS(X) \
    X(RESET_REGS) X(RESET_COEFF) X(COEFF_RD) X(NOT_STARTED) X(ONE_PER_START) X(TWO_STARTS) X(TIME_TICKS) X(TEMP_RANGE) X(TEMP_ROOM) X(TEMP_SPREAD) \
    X(TEMP_HELD) X(EVENT_CLEARS) X(IRQ_OFF) X(IRQ_ON) X(MASK_RD) X(MASK_CLR) X(STOP_EVENT) X(AFTER_STOP) X(STOP_IDLE) X(START_TWICE) X(PPI_START)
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
#define TEMP    0x4000C000u
#define EGU0    0x40014000u
#define START() GO(TEMP + 0x000)
#define STOP()  GO(TEMP + 0x004)
#define DATARDY (TEMP + 0x100)
#define RESULT  ((int32_t)R32(TEMP + 0x508))

static const struct { uint16_t at, value; } COEFF[17] = {
    { 0x520, 0x0326 }, { 0x524, 0x0348 }, { 0x528, 0x03AA }, { 0x52C, 0x040E }, { 0x530, 0x04BD }, { 0x534, 0x05A3 },          /* A0..A5 */
    { 0x540, 0x3FEF }, { 0x544, 0x3FBE }, { 0x548, 0x3FBE }, { 0x54C, 0x0012 }, { 0x550, 0x0124 }, { 0x554, 0x027C },          /* B0..B5 */
    { 0x560, 0x00E2 }, { 0x564, 0x0000 }, { 0x568, 0x0019 }, { 0x56C, 0x003C }, { 0x570, 0x0050 },                             /* T0..T4 */
};
static int32_t measure(void) { clr(DATARDY); START(); WAIT(ev(DATARDY)); return RESULT; }

int main(void)
{
    uint32_t m, i, v; int32_t t, lo, hi, ok;
    W(RESET_REGS) = ev(DATARDY) | R32(TEMP + 0x304) | R32(TEMP + 0x508);
    for (m = 0, i = 0; i < 17; i++) m |= (uint32_t)(R32(TEMP + COEFF[i].at) == COEFF[i].value) << i;
    W(RESET_COEFF) = m;
    for (m = 0, i = 0; i < 17; i++) {
        v = R32(TEMP + COEFF[i].at); R32(TEMP + COEFF[i].at) = v ^ 1; m |= (uint32_t)(R32(TEMP + COEFF[i].at) == (v ^ 1)) << i; R32(TEMP + COEFF[i].at) = v;
    }
    W(COEFF_RD) = m;
    watch_on(); counter_on(); xtal_on();                       /* the stated accuracy needs the crystal */

    wire(0, DATARDY, EVCOUNT); us(1000); W(NOT_STARTED) = counted(); STOP(); us(1000); W(STOP_IDLE) = counted();
    START(); us(1000); W(ONE_PER_START) = counted(); START(); us(1000); W(TWO_STARTS) = counted();
    counter_on(); START(); us(5); STOP(); us(1000); W(STOP_EVENT) = counted();
    counter_on(); START(); us(1000); W(AFTER_STOP) = counted();
    counter_on(); START(); us(10); START(); us(1000); W(START_TWICE) = counted();
    counter_on(); wire(1, EGU0 + 0x100, TEMP); wire2(1, CAP(0)); wire(2, DATARDY, CAP(1)); GO(EGU0); us(1000);
    W(PPI_START) = counted(); W(TIME_TICKS) = CAPV(1) - CAPV(0); unwire();

    lo = 100000; hi = -100000; ok = 1;
    for (i = 0; i < 10; i++) { t = measure(); if (t < lo) lo = t; if (t > hi) hi = t; if (t < -160 || t > 340) ok = 0; }
    W(TEMP_RANGE) = (uint32_t)ok; W(TEMP_SPREAD) = (uint32_t)(hi - lo); W(TEMP_ROOM) = (uint32_t)(t + 1000);
    us(200); W(TEMP_HELD) = RESULT == t && RESULT == t;

    irq_unpend(12); (void)measure(); us(5); W(IRQ_OFF) = irq_pending(12);
    R32(TEMP + 0x304) = 1; us(1); W(IRQ_ON) = irq_pending(12); W(MASK_RD) = R32(TEMP + 0x304);
    R32(TEMP + 0x308) = 1; W(MASK_CLR) = R32(TEMP + 0x304); clr(DATARDY); W(EVENT_CLEARS) = ev(DATARDY);
    done();
    return 0;
}
