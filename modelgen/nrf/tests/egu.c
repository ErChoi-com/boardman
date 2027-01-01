/* EGU0..EGU5 (PS 6.8): every trigger, every event, every mask bit, the six interrupt lines, and the way through PPI. */
#define WORDS(X) \
    X(RESET_EVENTS) X(RESET_MASKS) X(EGU0_MAP) X(EGU1_MAP) X(EGU2_MAP) X(EGU3_MAP) X(EGU4_MAP) X(EGU5_MAP) X(CLEAR_ONE) X(IRQ_LINES) X(IRQ_EACH_BIT) \
    X(IRQ_OTHER_BITS) X(IRQ_SHARED_RUNS) X(IRQ_SHARED_SEEN) X(INTEN_WR) X(INTENSET_RD) X(INTENCLR_RD) X(INTEN_HIGH_BITS) X(TASK_FROM_PPI) \
    X(EVENT_TO_PPI) X(OTHER_EVENT_PPI) X(LOOP_TICKS) X(EGUS_APART) X(LOWER_PRIORITY) X(HIGHER_PRIORITY)
/* nrf_test.h declares every IRQ<n>_Handler weak in this same file, which the compiler then refuses to see defined. The function-like macro renames only
   that declaration; the vector table still takes the handler below. */
void IRQ20_Handler(void);
#define IRQ20_Handler(x) spare20_(x)
void IRQ21_Handler(void);
#define IRQ21_Handler(x) spare21_(x)
#include "nrf_test.h"
#undef IRQ20_Handler
#undef IRQ21_Handler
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
/* TIMER3 as an event counter: PPI links end in EVCOUNT. */
#define EVCOUNT (TIMER3 + 0x008)
static inline void counter_on(void)
{ GO(TIMER3 + 0x004); R32(TIMER3 + 0x504) = 2; R32(TIMER3 + 0x508) = 3; R32(TIMER3 + 0x200) = 0; GO(TIMER3 + 0x00C); GO(TIMER3); }
static inline uint32_t counted(void) { GO(TIMER3 + 0x054); SYNC(); return R32(TIMER3 + 0x554); }
#define EGU(n) (0x40014000u + 0x1000u * (n))
#define EGUT(n, i) (EGU(n) + 4u * (i))
#define EGUE(n, i) (EGU(n) + 0x100u + 4u * (i))

static volatile uint32_t mode, runs, seen, trail;
enum { SHARED, LOWER, HIGHER };
static void note(uint32_t who) { trail = trail << 4 | who; }

static uint32_t flags(uint32_t n)
{ uint32_t m = 0; for (uint32_t i = 0; i < 16; i++) m |= (ev(EGUE(n, i)) & 1u) << i; return m; }
static void wipe(uint32_t n) { for (uint32_t i = 0; i < 16; i++) R32(EGUE(n, i)) = 0; (void)R32(EGU(n) + 0x100); SYNC(); }

void IRQ20_Handler(void)
{
    if (mode == SHARED) { runs++; seen |= flags(0); wipe(0); if (runs > 40) irq_off(20); return; }
    clr(EGUE(0, 0)); SYNC();
    if (mode == LOWER) { GO(EGUT(1, 0)); us(5); }
    note(2);
}
void IRQ21_Handler(void)
{
    clr(EGUE(1, 0)); SYNC();
    if (mode == HIGHER) { note(1); GO(EGUT(0, 0)); us(5); note(1); }     /* seen from outside: 1, EGU0's 2, 1 */
    else note(1);
}

int main(void)
{
    uint32_t n, i, m, a;
    runs = 0; seen = 0; trail = 0; mode = SHARED;
    for (a = 0, m = 0, n = 0; n < 6; n++) { a |= flags(n); m |= R32(EGU(n) + 0x300) | R32(EGU(n) + 0x304) | R32(EGU(n) + 0x308); }
    W(RESET_EVENTS) = a; W(RESET_MASKS) = m;
    watch_on(); counter_on();

#define MAP(k) for (m = 0, i = 0; i < 16; i++) { GO(EGUT(k, i)); us(2); if (flags(k) == 1u << i) m |= 1u << i; wipe(k); } W(EGU##k##_MAP) = m;
    MAP(0) MAP(1) MAP(2) MAP(3) MAP(4) MAP(5)

    for (i = 0; i < 16; i++) GO(EGUT(0, i));
    us(2); clr(EGUE(0, 3)); W(CLEAR_ONE) = flags(0); wipe(0);

    /* which NVIC line, which mask bit; no handler runs, we read the pending bits */
    for (m = 0, n = 0; n < 6; n++) {
        for (i = 20; i < 26; i++) irq_unpend(i);
        R32(EGU(n) + 0x304) = 1; GO(EGUT(n, 0)); us(2);
        for (a = 0, i = 20; i < 26; i++) a |= irq_pending(i) << (i - 20);
        if (a == 1u << n) m |= 1u << n;
        R32(EGU(n) + 0x308) = 1; wipe(n); irq_unpend(20 + n);
    }
    W(IRQ_LINES) = m;
    for (m = 0, a = 0, i = 0; i < 16; i++) {
        R32(EGU(0) + 0x300) = 1u << i; GO(EGUT(0, i)); us(2); m |= irq_pending(20) << i;
        R32(EGU(0) + 0x300) = 0; wipe(0); irq_unpend(20);
        R32(EGU(0) + 0x300) = 0xFFFFu & ~(1u << i); GO(EGUT(0, i)); us(2); a |= irq_pending(20) << i;
        R32(EGU(0) + 0x300) = 0; wipe(0); irq_unpend(20);
    }
    W(IRQ_EACH_BIT) = m; W(IRQ_OTHER_BITS) = a;
    R32(EGU(0) + 0x304) = 0x8021; GO(EGUT(0, 0)); GO(EGUT(0, 5)); GO(EGUT(0, 15)); us(2);
    irq_on(20); us(10); W(IRQ_SHARED_RUNS) = runs; W(IRQ_SHARED_SEEN) = seen; R32(EGU(0) + 0x308) = 0xFFFF;

    R32(EGU(0) + 0x300) = 0xA5A5; W(INTEN_WR) = R32(EGU(0) + 0x300);
    R32(EGU(0) + 0x304) = 2; W(INTENSET_RD) = R32(EGU(0) + 0x304);
    R32(EGU(0) + 0x308) = 1u << 15; W(INTENCLR_RD) = R32(EGU(0) + 0x308);
    R32(EGU(0) + 0x300) = 0xFFFF0000; W(INTEN_HIGH_BITS) = R32(EGU(0) + 0x300); R32(EGU(0) + 0x300) = 0;

    /* PPI on both sides */
    wire(0, EGUE(0, 0), EGUT(1, 4)); GO(EGUT(0, 0)); us(2); W(TASK_FROM_PPI) = ev(EGUE(1, 4)); unwire(); wipe(0); wipe(1);
    wire(0, EGUE(0, 0), EVCOUNT); GO(EGUT(0, 0)); us(2); GO(EGUT(0, 0)); us(2); W(EVENT_TO_PPI) = counted();
    counter_on(); GO(EGUT(0, 1)); us(2); W(OTHER_EVENT_PPI) = counted(); unwire(); wipe(0);
    wire(0, EGUE(0, 0), CAP(0)); wire(1, EGUE(0, 0), EGUT(1, 0)); wire(2, EGUE(1, 0), CAP(1));
    GO(EGUT(0, 0)); us(5); W(LOOP_TICKS) = CAPV(1) - CAPV(0); unwire(); wipe(0); wipe(1);
    for (i = 0; i < 16; i++) GO(EGUT(2, i));
    us(2); W(EGUS_APART) = flags(0) | flags(1) | flags(3) | flags(4) | flags(5); wipe(2);

    /* from one interrupt priority to another */
    *(volatile uint8_t *)(0xE000E400u + 20) = 1u << 5; *(volatile uint8_t *)(0xE000E400u + 21) = 3u << 5;
    irq_unpend(20); irq_unpend(21); R32(EGU(0) + 0x304) = 1; R32(EGU(1) + 0x304) = 1; irq_on(21);
    mode = LOWER; trail = 0; SYNC(); GO(EGUT(0, 0)); us(50); W(LOWER_PRIORITY) = trail;
    mode = HIGHER; trail = 0; SYNC(); GO(EGUT(1, 0)); us(50); W(HIGHER_PRIORITY) = trail;
    done();
    return 0;
}
