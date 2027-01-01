/* RTC (PS 6.22): start, rate, prescaler, the compare rules near the running count, overflow, EVTEN against INTEN, interrupts. LFCLK is the 32.768 kHz crystal,
   TIMER4 on the 32 MHz crystal is the stopwatch. */
#define WORDS(X) \
    X(RESET_REGS) X(CC_COUNT) X(CC_WIDTH) X(PRESC_RD) X(STOPPED_COUNT) X(FIRST_TICK) X(TICK_100) X(TICK_PRESC_9) X(TICK_PRESC_4095) X(PRESC_LOCKED) \
    X(PRESC_LOCKED_RATE) X(COMPARE_100) X(COUNTER_AT_COMPARE) X(EACH_CC_RTC0) X(EACH_CC_RTC1) X(EACH_CC_RTC2) X(CC0_CLEAR) X(CC0_CLEAR_CTRL) \
    X(CC_N_START) X(CC_N_START_CTRL) X(CC_N2_HITS) X(CC_N2_LATE) X(CC_N1_HITS) X(CC_N_HITS) X(CC_MOVED_OLD) X(CC_MOVED_NEW) X(CC_BEHIND) \
    X(TRIGOVR_COUNTER) X(OVRFLW_TICKS) X(OVRFLW_COUNTER) X(TICK_PERIODIC) X(STOP_HOLDS) X(START_RESUMES) X(CLEAR_RUNNING) X(CLEAR_STOPPED) \
    X(CLEAR_TO_CMP) X(EVTEN_RD) X(EVTENSET_RD) X(EVTENCLR_RD) X(INTEN_APART) X(ROUTE_EVTEN_PPI) X(ROUTE_EVTEN_FLAG) X(ROUTE_EVTEN_IRQ) \
    X(ROUTE_INTEN_PPI) X(ROUTE_INTEN_FLAG) X(ROUTE_INTEN_IRQ) X(ROUTE_NONE_TICK) X(ROUTE_NONE_OVRFLW) X(ROUTE_NONE_COMPARE) X(IRQ_LINES) X(IRQ_BITS) \
    X(PPI_START_STOP) X(CC3_RTC0)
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
#define RTC0 0x4000B000u
#define RTC1 0x40011000u
#define RTC2 0x40024000u
#define EGU0 0x40014000u
static const uint32_t R[3] = { RTC0, RTC1, RTC2 };
static const uint8_t LINE[3] = { 11, 17, 36 };
#define START(r)    GO((r) + 0x000)
#define STOP(r)     GO((r) + 0x004)
#define CLEAR(r)    GO((r) + 0x008)
#define TRIGOVR(r)  GO((r) + 0x00C)
#define TICK(r)     ((r) + 0x100)
#define OVRFLW(r)   ((r) + 0x104)
#define CMP(r, n)   ((r) + 0x140 + 4 * (n))
#define INTENSET(r) R32((r) + 0x304)
#define INTENCLR(r) R32((r) + 0x308)
#define EVTEN(r)    R32((r) + 0x340)
#define EVTENSET(r) R32((r) + 0x344)
#define EVTENCLR(r) R32((r) + 0x348)
#define COUNTER(r)  R32((r) + 0x504)
#define PRESC(r)    R32((r) + 0x508)
#define CC(r, n)    R32((r) + 0x540 + 4 * (n))

/* Stopped and cleared (each task needs up to 46 us), CC far away, masks off, events cleared. Nothing of an RTC is touched while an event is expected to go
   out over PPI: a real chip may then send it twice (erratum 179). */
static void fresh(uint32_t r, uint32_t presc)
{
    STOP(r); us(100); PRESC(r) = presc; CLEAR(r); us(100);
    EVTENCLR(r) = 0xFFFFFFFF; INTENCLR(r) = 0xFFFFFFFF;
    for (uint32_t i = 0; i < (r == RTC0 ? 3u : 4u); i++) CC(r, i) = 0x800000;
    us(70);
    clr(TICK(r)); clr(OVRFLW(r)); for (uint32_t i = 0; i < 4; i++) clr(CMP(r, i));
}
static void tick_edge(uint32_t r) { clr(TICK(r)); WAIT(ev(TICK(r))); }       /* returns just after an increment */
/* time of n TICKs by PPI: TIMER3 counts them, its compares at 1 and 1+n take the time */
static uint32_t tick_time(uint32_t r, uint32_t n, uint32_t wait_us)
{
    counter_on(); R32(TIMER3 + 0x540) = 1; R32(TIMER3 + 0x544) = 1 + n;
    wire(1, TIMER3 + 0x140, CAP(0)); wire(2, TIMER3 + 0x144, CAP(1)); wire(0, TICK(r), EVCOUNT);
    us(wait_us); unwire();
    return CAPV(1) - CAPV(0);
}
static uint32_t each_cc(uint32_t r, uint32_t n)
{
    uint32_t m = 0;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t a = 0;
        fresh(r, 0); EVTENSET(r) = 0xFu << 16; for (uint32_t k = 0; k < n; k++) CC(r, k) = 5 + 10 * ((k + i) % n);
        START(r); us(30 + 305 * (i + 1));                       /* between the matches of slot i and slot i+1 */
        for (uint32_t k = 0; k < n; k++) a |= ev(CMP(r, k)) << k;
        for (uint32_t k = 0; k < n; k++) if ((a >> k & 1) != ((k + i) % n <= i)) a = 0x100;
        if (a < 0x100) m |= 1u << i;
    }
    STOP(r);
    return m;
}
static uint32_t irq_of(uint32_t r) { return irq_pending(r == RTC0 ? 11 : r == RTC1 ? 17 : 36); }

int main(void)
{
    uint32_t m, i, n, a, c;
    watch_on(); counter_on(); xtal_on();
    R32(CLOCK + 0x518) = 1; GO(CLOCK + 0x008);                  /* the 32.768 kHz crystal: typically 0.25 s */
    for (i = 0; i < 30 && !ev(CLOCK + 0x104); i++) us(50000);
    if (!ev(CLOCK + 0x104)) RESULTS[W_TIMEOUTS]++;

    /* the reset state; read only now, as RTC registers may read wrong until LFCLK has run (erratum 20) */
    for (m = 0, n = 0; n < 3; n++) {
        m |= COUNTER(R[n]) | PRESC(R[n]) | EVTEN(R[n]) | INTENSET(R[n]) | ev(TICK(R[n])) | ev(OVRFLW(R[n]));
        for (i = 0; i < (n ? 4u : 3u); i++) m |= CC(R[n], i) | ev(CMP(R[n], i));
    }
    W(RESET_REGS) = m;
    for (m = 0, n = 0; n < 3; n++)
        for (i = 0; i < (n ? 4u : 3u); i++) { CC(R[n], i) = 0x5A00 + i; us(1); if (CC(R[n], i) == 0x5A00 + i) m += 1u << (4 * n); }
    W(CC_COUNT) = m; CC(RTC1, 0) = 0xFFFFFF; W(CC_WIDTH) = CC(RTC1, 0);
    CC(RTC0, 3) = 5; W(CC3_RTC0) = CC(RTC0, 3);
    PRESC(RTC1) = 0xFFF; W(PRESC_RD) = PRESC(RTC1); PRESC(RTC1) = 0;
    us(200); W(STOPPED_COUNT) = COUNTER(RTC1);

    /* start and rate */
    fresh(RTC1, 0); EVTENSET(RTC1) = 1;
    wire(0, EGU0 + 0x100, RTC1); wire2(0, CAP(0)); wire(1, TICK(RTC1), CAP(1)); wire2(1, PPI + 0x004);   /* DIS of group 0: only the first TICK */
    R32(PPI + 0x800) = 2; GO(EGU0); us(200); W(FIRST_TICK) = CAPV(1) - CAPV(0); unwire(); R32(PPI + 0x800) = 0;
    W(TICK_100) = tick_time(RTC1, 100, 3300);
    PRESC(RTC1) = 7; us(70); W(PRESC_LOCKED) = PRESC(RTC1); W(PRESC_LOCKED_RATE) = tick_time(RTC1, 100, 3300);
    fresh(RTC1, 9); EVTENSET(RTC1) = 1; START(RTC1); W(TICK_PRESC_9) = tick_time(RTC1, 10, 4000);
    fresh(RTC1, 4095); EVTENSET(RTC1) = 3u << 16; CC(RTC1, 0) = 1; CC(RTC1, 1) = 2;
    wire(0, CMP(RTC1, 0), CAP(0)); wire(1, CMP(RTC1, 1), CAP(1)); START(RTC1); us(130000); us(130000);
    W(TICK_PRESC_4095) = CAPV(1) - CAPV(0); unwire();

    /* compare */
    fresh(RTC1, 0); EVTENSET(RTC1) = 3u << 16; CC(RTC1, 0) = 20; CC(RTC1, 1) = 120;
    wire(0, CMP(RTC1, 0), CAP(0)); wire(1, CMP(RTC1, 1), CAP(1)); START(RTC1); us(4000);
    W(COMPARE_100) = CAPV(1) - CAPV(0); unwire();
    a = (COUNTER(RTC1) + 20) & 0xFFFFFF; CC(RTC1, 2) = a; EVTENSET(RTC1) = 1u << 18; WAIT(ev(CMP(RTC1, 2)));
    c = COUNTER(RTC1); W(COUNTER_AT_COMPARE) = c == a || c == a + 1;
    W(EACH_CC_RTC0) = each_cc(RTC0, 3); W(EACH_CC_RTC1) = each_cc(RTC1, 4); W(EACH_CC_RTC2) = each_cc(RTC2, 4);

    fresh(RTC1, 0); EVTENSET(RTC1) = 3u << 16; START(RTC1); us(400); CC(RTC1, 0) = 0; CC(RTC1, 1) = 5; us(100);
    clr(CMP(RTC1, 0)); clr(CMP(RTC1, 1)); CLEAR(RTC1); us(300); W(CC0_CLEAR) = ev(CMP(RTC1, 0)); W(CC0_CLEAR_CTRL) = ev(CMP(RTC1, 1));
    STOP(RTC1); us(100); a = COUNTER(RTC1); CC(RTC1, 0) = a; CC(RTC1, 1) = a + 4; us(100); clr(CMP(RTC1, 0)); clr(CMP(RTC1, 1));
    START(RTC1); us(300); W(CC_N_START) = ev(CMP(RTC1, 0)); W(CC_N_START_CTRL) = ev(CMP(RTC1, 1));

    /* CC written close to the running count */
    EVTENSET(RTC1) = 1;
#define NEAR(ahead, tries, hits, late) for (hits = 0, late = 0, i = 0; i < tries; i++) { \
        CC(RTC1, 0) = (COUNTER(RTC1) + 0x1000) & 0xFFFFFF; us(100); clr(CMP(RTC1, 0)); \
        tick_edge(RTC1); us(3 * (i % 7)); CC(RTC1, 0) = (COUNTER(RTC1) + (ahead)) & 0xFFFFFF; \
        us(92); if (!ev(CMP(RTC1, 0))) late++; us(200); hits += ev(CMP(RTC1, 0)); }
    NEAR(2, 30, m, a) W(CC_N2_HITS) = m; W(CC_N2_LATE) = a;
    NEAR(1, 20, m, a) W(CC_N1_HITS) = m;
    NEAR(0, 20, m, a) W(CC_N_HITS) = m;
    CC(RTC1, 0) = (COUNTER(RTC1) + 0x1000) & 0xFFFFFF; us(100); clr(CMP(RTC1, 0));
    a = COUNTER(RTC1); CC(RTC1, 0) = a + 10; us(60); CC(RTC1, 0) = a + 30; us(600); W(CC_MOVED_OLD) = ev(CMP(RTC1, 0));
    us(500); W(CC_MOVED_NEW) = ev(CMP(RTC1, 0)); clr(CMP(RTC1, 0));
    CC(RTC1, 0) = COUNTER(RTC1) - 5; us(300); W(CC_BEHIND) = ev(CMP(RTC1, 0));

    /* overflow */
    EVTENSET(RTC1) = 2; EVTENCLR(RTC1) = 1; clr(OVRFLW(RTC1));
    wire(0, EGU0 + 0x100, RTC1 + 0x00C); wire2(0, CAP(0)); wire(1, OVRFLW(RTC1), CAP(1));
    GO(EGU0); us(80); W(TRIGOVR_COUNTER) = COUNTER(RTC1); us(520); W(OVRFLW_TICKS) = CAPV(1) - CAPV(0);
    unwire(); TRIGOVR(RTC1); us(70); clr(OVRFLW(RTC1)); WAIT(ev(OVRFLW(RTC1))); W(OVRFLW_COUNTER) = COUNTER(RTC1);

    /* tick, stop, start, clear */
    EVTENCLR(RTC1) = 2; EVTENSET(RTC1) = 1; counter_on(); wire(0, TICK(RTC1), EVCOUNT); us(320); R32(PPI + 0x508) = 1; W(TICK_PERIODIC) = counted(); unwire();
    us(700); STOP(RTC1); us(100); a = COUNTER(RTC1); us(200); W(STOP_HOLDS) = COUNTER(RTC1) - a;
    START(RTC1); us(200); W(START_RESUMES) = COUNTER(RTC1) - a;
    CLEAR(RTC1); us(100); W(CLEAR_RUNNING) = COUNTER(RTC1);
    us(300); STOP(RTC1); us(100); CLEAR(RTC1); us(100); W(CLEAR_STOPPED) = COUNTER(RTC1);
    fresh(RTC1, 0); EVTENSET(RTC1) = 1u << 16; START(RTC1); us(1000); CC(RTC1, 0) = 10; us(100);
    wire(0, EGU0 + 0x100, RTC1 + 0x008); wire2(0, CAP(0)); wire(1, CMP(RTC1, 0), CAP(1)); GO(EGU0); us(450);
    W(CLEAR_TO_CMP) = CAPV(1) - CAPV(0); unwire();

    /* EVTEN and INTEN */
    fresh(RTC1, 0); EVTEN(RTC1) = 0xF0003; W(EVTEN_RD) = EVTEN(RTC1); W(INTEN_APART) = INTENSET(RTC1); EVTEN(RTC1) = 0;
    EVTENSET(RTC1) = 3; EVTENSET(RTC1) = 3u << 16; W(EVTENSET_RD) = EVTENSET(RTC1);
    EVTENCLR(RTC1) = 2; EVTENCLR(RTC1) = 1u << 16; W(EVTENCLR_RD) = EVTENCLR(RTC1);
#define ROUTE(P, evt, inte) fresh(RTC1, 0); irq_unpend(17); counter_on(); EVTENSET(RTC1) = evt; INTENSET(RTC1) = inte; START(RTC1); us(100); \
    wire(0, TICK(RTC1), EVCOUNT); us(320); R32(PPI + 0x508) = 1; W(P##_PPI) = counted(); W(P##_FLAG) = ev(TICK(RTC1)); W(P##_IRQ) = irq_pending(17); unwire();
    ROUTE(ROUTE_EVTEN, 1, 0) ROUTE(ROUTE_INTEN, 0, 1)
    fresh(RTC1, 0); CC(RTC1, 0) = 5; START(RTC1); us(60); TRIGOVR(RTC1); us(950); i = COUNTER(RTC1);
    W(ROUTE_NONE_TICK) = ev(TICK(RTC1)) | (i < 6 || i > 100 ? 0x100 : 0); W(ROUTE_NONE_OVRFLW) = ev(OVRFLW(RTC1)); W(ROUTE_NONE_COMPARE) = ev(CMP(RTC1, 0));

    /* interrupts: pending bits only, no handler */
    for (m = 0, n = 0; n < 3; n++) {
        fresh(R[n], 0); for (i = 0; i < 3; i++) irq_unpend(LINE[i]);
        EVTENSET(R[n]) = 1; INTENSET(R[n]) = 1; START(R[n]); us(200);
        for (a = 0, i = 0; i < 3; i++) a |= irq_pending(LINE[i]) << i;
        if (a == 1u << n) m |= 1u << n;
        INTENCLR(R[n]) = 1; STOP(R[n]);
    }
    W(IRQ_LINES) = m;
    fresh(RTC1, 0); EVTENSET(RTC1) = 0xF0003; for (i = 0; i < 4; i++) CC(RTC1, i) = 3;
    START(RTC1); us(60); TRIGOVR(RTC1); us(950); STOP(RTC1); us(100);                       /* all six events are up, the counter stands */
    { static const uint8_t bit[6] = { 0, 1, 16, 17, 18, 19 };
      static const uint32_t at[6] = { TICK(RTC1), OVRFLW(RTC1), CMP(RTC1, 0), CMP(RTC1, 1), CMP(RTC1, 2), CMP(RTC1, 3) };
      for (m = 0, n = 0; n < 6; n++) {
          INTENCLR(RTC1) = 0xFFFFFFFF; (void)INTENSET(RTC1); irq_unpend(17);
          INTENSET(RTC1) = 1u << bit[n]; us(1); a = irq_of(RTC1);                            /* its own event is up */
          clr(at[n]); us(1); irq_unpend(17); us(1); if (a && !irq_of(RTC1)) m |= 1u << n;    /* gone with that event, although later ones are still up */
      } }
    W(IRQ_BITS) = m; INTENCLR(RTC1) = 0xFFFFFFFF;

    fresh(RTC1, 0); wire(0, EGU0 + 0x100, RTC1); wire2(0, RTC1 + 0x004); GO(EGU0); us(300); W(PPI_START_STOP) = COUNTER(RTC1) != 0;
    done();
    return 0;
}
