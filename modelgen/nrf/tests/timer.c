/* TIMER (PS 6.30): rates, widths, modes, compare and capture, shortcuts, interrupts, tasks that fall together. TIMER4 (32 bit, 16 MHz) is the stopwatch. */
#define WORDS(X) \
    X(RESET_OTHERS) X(RESET_PRESC_ALL) X(CC_COUNT) X(START_RUNS) X(NOT_STARTED) X(HOLD) X(RESUME_TICKS) X(CLEAR_RUNNING) X(CLEAR_STOPPED) X(RATE_P0) \
    X(RATE_P1) X(RATE_P2) X(RATE_P3) X(RATE_P4) X(RATE_P5) X(RATE_P6) X(RATE_P7) X(RATE_P8) X(RATE_P9) X(BITS_8) X(BITS_16) X(BITS_24) \
    X(BITS_32_NO_WRAP) X(COUNT_8) X(COUNT_16) X(CC_HIGH_IGNORED) X(CC_ZERO_ON_WRAP) X(MODE_COUNTER) X(MODE_LOWPOWER) X(COUNTER_NO_CLOCK) \
    X(COUNT_TIMER_MODE) X(COUNT_NOT_STARTED) X(COMPARE_BEFORE) X(COMPARE_AT) X(EVENT_STAYS) X(EVENT_AFTER_CC_WRITE) X(EVENT_ONCE) X(CC_MOVED_OLD) \
    X(CC_MOVED_NEW) X(CC_BEHIND) X(CC_EQUAL_NOW) X(CC_ZERO_CLEAR) X(CC_ZERO_START) X(CAPTURE_MAP) X(CAPTURE_EVENT) X(SHORT_CLEAR_MAP) \
    X(SHORT_STOP_MAP) X(SHORT_OFF_COUNT) X(SHORT_BOTH) X(SHORT_PERIOD) X(IRQ_LINES) X(IRQ_BITS) X(MASK_RD) X(PPI_START_STOP) X(PPI_START_ONLY) \
    X(PPI_STOP_RUNNING) X(PPI_CLEAR_CAPTURE) X(SHUTDOWN_HOLDS) X(SHUTDOWN_COUNT) X(PRESC_RD) X(ALL_RUN)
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
static const uint32_t T[5] = { 0x40008000u, 0x40009000u, TIMER2, TIMER3, TIMER4 };
static const uint8_t LINE[5] = { 8, 9, 10, 26, 27 };
#define TIMER0 0x40008000u
#define TIMER1 0x40009000u
#define EGU0   0x40014000u
#define START(t)   GO((t) + 0x000)
#define STOP(t)    GO((t) + 0x004)
#define COUNT(t)   GO((t) + 0x008)
#define CLEAR(t)   GO((t) + 0x00C)
#define CAPT(t, n) ((t) + 0x040 + 4 * (n))
#define CMP(t, n)  ((t) + 0x140 + 4 * (n))
#define SHORTS(t)  R32((t) + 0x200)
#define CC(t, n)   R32((t) + 0x540 + 4 * (n))

static uint32_t grab(uint32_t t, uint32_t n) { GO(CAPT(t, n)); SYNC(); return CC(t, n); }
/* stopped, cleared, no shorts, events cleared */
static void fresh(uint32_t t, uint32_t mode, uint32_t bits, uint32_t presc)
{
    STOP(t); SHORTS(t) = 0; R32(t + 0x504) = mode; R32(t + 0x508) = bits; R32(t + 0x510) = presc; CLEAR(t);
    for (uint32_t i = 0; i < 4; i++) { CC(t, i) = 0xFFFFFFFF; R32(CMP(t, i)) = 0; }
    if (t == TIMER3) for (uint32_t i = 4; i < 6; i++) { CC(t, i) = 0xFFFFFFFF; R32(CMP(t, i)) = 0; }
    (void)R32(CMP(t, 0)); SYNC();
}
/* counts one by one; two COUNTs are kept more than one 16 MHz period (4 CPU cycles) apart */
static void steps(uint32_t t, uint32_t n)
{ while (n--) { COUNT(t); SYNC(); (void)R32(t + 0x504); (void)R32(t + 0x504); __asm volatile("nop\n nop\n nop\n nop"); } }

/* up to about 1.5 s, for the 24-bit round */
static void until(uint32_t event) { uint32_t n = 140000; while (!ev(event) && --n) us(10); if (!n) RESULTS[W_TIMEOUTS]++; us(1); }

int main(void)
{
    uint32_t m, i, n, a;
    for (m = 0, a = 0, n = 0; n < 5; n++) {
        a |= (uint32_t)(R32(T[n] + 0x510) == 4) << n;
        if (n < 4) m |= R32(T[n] + 0x504) | R32(T[n] + 0x508) | R32(T[n] + 0x200) | R32(T[n] + 0x304);
        if (n < 4) for (i = 0; i < 4; i++) m |= CC(T[n], i) | R32(CMP(T[n], i));
    }
    W(RESET_PRESC_ALL) = a; W(RESET_OTHERS) = m;
    for (m = 0, n = 0; n < 5; n++)
        for (i = 0; i < (n < 3 ? 4u : 6u); i++) { CC(T[n], i) = 0x5A00 + i; if (CC(T[n], i) == 0x5A00 + i) m += 1u << (4 * n); CC(T[n], i) = 0; }
    W(CC_COUNT) = m;
    watch_on(); xtal_on();

    /* start, stop, resume, clear: TIMER2 at 1 MHz against TIMER4 */
    fresh(TIMER2, 0, 3, 4); us(100); W(NOT_STARTED) = grab(TIMER2, 0);
    START(TIMER2); us(100); W(START_RUNS) = grab(TIMER2, 0);
    STOP(TIMER2); us(2); a = grab(TIMER2, 0); us(100); W(HOLD) = grab(TIMER2, 0) - a;
    CC(TIMER2, 1) = a + 100; wire(0, EGU0 + 0x100, TIMER2); wire2(0, CAP(0)); wire(1, CMP(TIMER2, 1), CAP(1));
    GO(EGU0); us(150); W(RESUME_TICKS) = CAPV(1) - CAPV(0);
    fresh(TIMER2, 0, 3, 4); unwire();
    CC(TIMER2, 0) = 100; fresh(TIMER1, 0, 3, 0); CC(TIMER1, 0) = 800;                     /* TIMER1 gives the 50 us */
    wire(0, EGU0 + 0x100, TIMER2); wire2(0, TIMER1); wire(1, CMP(TIMER1, 0), TIMER2 + 0x00C);
    wire(2, EGU0 + 0x100, CAP(0)); wire(3, CMP(TIMER2, 0), CAP(1));
    GO(EGU0); us(200); W(CLEAR_RUNNING) = CAPV(1) - CAPV(0); unwire();
    fresh(TIMER2, 2, 3, 0); START(TIMER2); steps(TIMER2, 5); STOP(TIMER2); CLEAR(TIMER2); us(2); W(CLEAR_STOPPED) = grab(TIMER2, 0);

    /* each prescaler: 32 counts between two compares */
#define RATE(p) fresh(TIMER2, 0, 3, p); CC(TIMER2, 0) = 40; CC(TIMER2, 1) = 72; wire(0, CMP(TIMER2, 0), CAP(0)); wire(1, CMP(TIMER2, 1), CAP(1)); \
    START(TIMER2); WAIT(ev(CMP(TIMER2, 1))); us(1); W(RATE_P##p) = CAPV(1) - CAPV(0); unwire();
    RATE(0) RATE(1) RATE(2) RATE(3) RATE(4) RATE(5) RATE(6) RATE(7) RATE(8) RATE(9)

    /* widths: time from one match to the next of the same CC is the whole round */
#define ROUND(name, bits, presc) fresh(TIMER2, 0, bits, presc); CC(TIMER2, 0) = 5; wire(0, CMP(TIMER2, 0), CAP(0)); START(TIMER2); \
    until(CMP(TIMER2, 0)); a = CAPV(0); clr(CMP(TIMER2, 0)); until(CMP(TIMER2, 0)); W(name) = CAPV(0) - a; unwire();
    ROUND(BITS_8, 1, 4) ROUND(BITS_16, 0, 0) ROUND(BITS_24, 2, 0)
    fresh(TIMER2, 2, 1, 0); START(TIMER2); steps(TIMER2, 300); W(COUNT_8) = grab(TIMER2, 0);
    fresh(TIMER2, 2, 0, 0); fresh(TIMER1, 2, 3, 0); START(TIMER2); START(TIMER1);
    for (i = 0; i < 66000; i++) { COUNT(TIMER2); steps(TIMER1, 1); }
    W(COUNT_16) = grab(TIMER2, 0); W(BITS_32_NO_WRAP) = grab(TIMER1, 0);
    fresh(TIMER2, 2, 1, 0); CC(TIMER2, 0) = 0x1234; START(TIMER2); steps(TIMER2, 0x33); a = ev(CMP(TIMER2, 0)) << 1; steps(TIMER2, 1); us(1);
    W(CC_HIGH_IGNORED) = a | ev(CMP(TIMER2, 0));
    fresh(TIMER2, 2, 1, 0); CC(TIMER2, 0) = 0; START(TIMER2); steps(TIMER2, 5); clr(CMP(TIMER2, 0)); steps(TIMER2, 250); us(1);
    a = ev(CMP(TIMER2, 0)) << 1; steps(TIMER2, 1); us(1); W(CC_ZERO_ON_WRAP) = a | ev(CMP(TIMER2, 0));

    /* the two counter modes, and COUNT in timer mode */
    fresh(TIMER2, 1, 3, 9); START(TIMER2); steps(TIMER2, 7); W(MODE_COUNTER) = grab(TIMER2, 0);
    fresh(TIMER2, 2, 3, 9); START(TIMER2); us(100); W(COUNTER_NO_CLOCK) = grab(TIMER2, 0); steps(TIMER2, 7); W(MODE_LOWPOWER) = grab(TIMER2, 0);
    fresh(TIMER2, 0, 3, 9); START(TIMER2); steps(TIMER2, 10); W(COUNT_TIMER_MODE) = grab(TIMER2, 0);
    fresh(TIMER2, 2, 3, 0); steps(TIMER2, 4); W(COUNT_NOT_STARTED) = grab(TIMER2, 0);

    /* the event: when it comes, how it goes */
    fresh(TIMER2, 2, 3, 0); CC(TIMER2, 0) = 3; START(TIMER2); steps(TIMER2, 2); us(1); W(COMPARE_BEFORE) = ev(CMP(TIMER2, 0));
    steps(TIMER2, 1); us(1); W(COMPARE_AT) = ev(CMP(TIMER2, 0));
    CC(TIMER2, 0) = 1000; us(1); W(EVENT_AFTER_CC_WRITE) = ev(CMP(TIMER2, 0)); CC(TIMER2, 0) = 3; us(1);
    clr(CMP(TIMER2, 0)); steps(TIMER2, 5); us(1); W(EVENT_ONCE) = ev(CMP(TIMER2, 0));
    CLEAR(TIMER2); us(1); steps(TIMER2, 6); STOP(TIMER2); CLEAR(TIMER2); us(1); W(EVENT_STAYS) = ev(CMP(TIMER2, 0));

    /* CC written while running, 1 MHz */
    fresh(TIMER2, 0, 3, 4); CC(TIMER2, 0) = 200; START(TIMER2); us(50); CC(TIMER2, 0) = 400; us(250);
    W(CC_MOVED_OLD) = ev(CMP(TIMER2, 0)); us(150); W(CC_MOVED_NEW) = ev(CMP(TIMER2, 0));
    clr(CMP(TIMER2, 0)); CC(TIMER2, 0) = 100; us(200); W(CC_BEHIND) = ev(CMP(TIMER2, 0));
    fresh(TIMER2, 2, 3, 0); START(TIMER2); steps(TIMER2, 5); CC(TIMER2, 0) = 5; us(2); W(CC_EQUAL_NOW) = ev(CMP(TIMER2, 0));
    CC(TIMER2, 1) = 0; us(1); clr(CMP(TIMER2, 1)); CLEAR(TIMER2); us(2); W(CC_ZERO_CLEAR) = ev(CMP(TIMER2, 1));
    fresh(TIMER2, 2, 3, 0); CC(TIMER2, 1) = 0; us(1); clr(CMP(TIMER2, 1)); START(TIMER2); us(2); W(CC_ZERO_START) = ev(CMP(TIMER2, 1));

    /* captures and shortcuts, all six of TIMER3 */
    for (m = 0, n = 0; n < 6; n++) {
        fresh(TIMER3, 2, 3, 0); START(TIMER3); steps(TIMER3, 123); GO(CAPT(TIMER3, n)); SYNC();
        for (a = 0, i = 0; i < 6; i++) a |= (uint32_t)(CC(TIMER3, i) == 123) << i;
        if (a == 1u << n) m |= 1u << n;
    }
    W(CAPTURE_MAP) = m; us(2); W(CAPTURE_EVENT) = ev(CMP(TIMER3, 5));
    for (m = 0, a = 0, n = 0; n < 6; n++) {
        fresh(TIMER3, 2, 3, 0); CC(TIMER3, n) = 20; SHORTS(TIMER3) = 1u << n; START(TIMER3); steps(TIMER3, 23);
        m |= (uint32_t)(grab(TIMER3, (n + 1) % 6) == 3) << n;
        fresh(TIMER3, 0, 3, 4); CC(TIMER3, n) = 20; SHORTS(TIMER3) = 1u << (8 + n); START(TIMER3); us(60);
        a |= (uint32_t)(grab(TIMER3, (n + 1) % 6) == 20) << n;
    }
    W(SHORT_CLEAR_MAP) = m; W(SHORT_STOP_MAP) = a;
    fresh(TIMER3, 2, 3, 0); CC(TIMER3, 0) = 20; START(TIMER3); steps(TIMER3, 23); W(SHORT_OFF_COUNT) = grab(TIMER3, 1);
    fresh(TIMER3, 0, 3, 4); CC(TIMER3, 0) = 20; SHORTS(TIMER3) = 0x101; START(TIMER3); us(70); W(SHORT_BOTH) = grab(TIMER3, 1);
    /* TIMER3 counts TIMER2's periods; its compares at 1 and 11 mark ten of them */
    counter_on(); CC(TIMER3, 0) = 1; CC(TIMER3, 1) = 11; fresh(TIMER2, 0, 3, 4); CC(TIMER2, 0) = 50; SHORTS(TIMER2) = 1;
    wire(0, CMP(TIMER2, 0), EVCOUNT); wire(1, CMP(TIMER3, 0), CAP(0)); wire(2, CMP(TIMER3, 1), CAP(1));
    START(TIMER2); us(700); W(SHORT_PERIOD) = CAPV(1) - CAPV(0); unwire(); STOP(TIMER2);

    /* interrupts: pending bits only, no handler */
    for (m = 0, n = 0; n < 5; n++) {
        if (n < 4) fresh(T[n], 0, 3, 0);
        for (i = 0; i < 5; i++) irq_unpend(LINE[i]);
        CC(T[n], 0) = n < 4 ? 50 : now() + 800; clr(CMP(T[n], 0)); R32(T[n] + 0x304) = 1u << 16; START(T[n]); us(60);
        for (a = 0, i = 0; i < 5; i++) a |= irq_pending(LINE[i]) << i;
        if (a == 1u << n) m |= 1u << n;
        R32(T[n] + 0x308) = 1u << 16; if (n < 4) STOP(T[n]);
    }
    W(IRQ_LINES) = m;
    for (m = 0, n = 0; n < 6; n++) {
        fresh(TIMER3, 2, 3, 0); for (i = 0; i < 6; i++) CC(TIMER3, i) = 3;
        START(TIMER3); steps(TIMER3, 4); us(1);                                           /* all six events are up */
        for (i = 0; i < 6; i++) if (i != n) clr(CMP(TIMER3, i));
        irq_unpend(26); R32(TIMER3 + 0x304) = 0x3F0000u & ~(1u << (16 + n)); us(1); a = irq_pending(26);
        R32(TIMER3 + 0x304) = 1u << (16 + n); us(1); if (!a && irq_pending(26)) m |= 1u << n;
        R32(TIMER3 + 0x308) = 0x3F0000;
    }
    W(IRQ_BITS) = m; R32(TIMER3 + 0x304) = 0x3F0000; W(MASK_RD) = R32(TIMER3 + 0x304); R32(TIMER3 + 0x308) = 0x3F0000;

    /* tasks in the same instant, by one PPI channel and its fork */
    fresh(TIMER2, 0, 3, 4); wire(0, EGU0 + 0x100, TIMER2); wire2(0, TIMER2 + 0x004); GO(EGU0); us(100); W(PPI_START_STOP) = grab(TIMER2, 0);
    wire2(0, 0); GO(EGU0); us(100); W(PPI_START_ONLY) = grab(TIMER2, 0);
    wire2(0, TIMER2 + 0x004); GO(EGU0); us(2); a = grab(TIMER2, 0); us(100); W(PPI_STOP_RUNNING) = grab(TIMER2, 0) - a; unwire();
    fresh(TIMER2, 2, 3, 0); START(TIMER2); steps(TIMER2, 5); wire(0, EGU0 + 0x100, TIMER2 + 0x00C); wire2(0, CAPT(TIMER2, 1)); GO(EGU0); us(2);
    W(PPI_CLEAR_CAPTURE) = CC(TIMER2, 1); unwire();

    fresh(TIMER2, 0, 3, 4); START(TIMER2); us(100); GO(TIMER2 + 0x010); us(2); a = grab(TIMER2, 0); us(100);
    W(SHUTDOWN_HOLDS) = grab(TIMER2, 0) - a; W(SHUTDOWN_COUNT) = a;
    STOP(TIMER2); R32(TIMER2 + 0x510) = 9; R32(TIMER2 + 0x508) = 3; W(PRESC_RD) = R32(TIMER2 + 0x510) << 4 | R32(TIMER2 + 0x508);

    /* four timers at 16, 8, 2 and 1 MHz over the same 200 us, started and captured by one event each */
    fresh(TIMER0, 0, 3, 0); fresh(TIMER1, 0, 3, 1); fresh(TIMER2, 0, 3, 3); fresh(TIMER3, 0, 3, 4);
    for (i = 0; i < 4; i++) { wire(i, EGU0 + 0x100, T[i]); wire(4 + i, EGU0 + 0x104, CAPT(T[i], 0)); }
    wire(8, EGU0 + 0x100, CAP(0)); wire(9, EGU0 + 0x104, CAP(1));
    GO(EGU0); us(200); GO(EGU0 + 4); us(2); a = CAPV(1) - CAPV(0);
    { static const uint8_t sh[4] = { 0, 1, 3, 4 };
      for (m = 0, i = 0; i < 4; i++) { uint32_t c = CC(T[i], 0) << sh[i]; if (c + a / 50 >= a && c <= a + a / 50) m |= 1u << i; } }
    W(ALL_RUN) = m;
    done();
    return 0;
}
