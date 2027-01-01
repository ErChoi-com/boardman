/* GPIO (PS 6.9) and GPIOTE (PS 6.10): pins driven from outside first ("inputs" in the JSON), then pins that the chip moves itself, by its outputs and by its
   pull resistors: levels, drive modes, SENSE, LATCH, DETECT, PORT, tasks and their priority, events, interrupts. */
#define WORDS(X) \
    X(RESET_CNF) X(RESET_OTHERS) X(EXT_BEFORE) X(EXT_AFTER) X(EXT_EDGES) X(EXT_LOW_TICKS) X(EXT_RISE_TICKS) X(EXT_PORT_TICKS) X(EXT_LATCH) X(EXT_IRQ) \
    X(OUT_RD) X(OUTSET_RD) X(OUTCLR_RD) X(DIR_IN_CNF) X(CNF_IN_DIR) X(DIRCLR_RD) X(LOOP_HIGH) X(LOOP_LOW) X(LOOP_P1) X(PULL_UP) X(PULL_DOWN) \
    X(DRIVE_S0D1) X(DRIVE_S0D1_DOWN) X(DRIVE_D0S1) X(DRIVE_D0S1_DOWN) X(IN_BUFFER_OFF) X(LATCH_SET) X(LATCH_NO_SENSE) X(LATCH_STAYS) X(LATCH_ZERO) \
    X(LATCH_CLEARED) X(LATCH_HELD) X(LATCH_LOW) X(LATCH_P1) X(PORT_FIRST) X(PORT_HELD) X(PORT_SECOND_PIN) X(PORT_AGAIN) X(PORT_LATE_SENSE) X(PORT_LOW) \
    X(PORT_P1) X(LDET_FIRST) X(LDET_HOLDS) X(LDET_ONE_OF_TWO) X(LDET_LAST) X(LDET_CLEAR_HELD) X(LDET_DEFAULT_CTRL) X(TASK_OUTINIT) X(TASK_SET_CLR) \
    X(TASK_OUT_LOTOHI) X(TASK_OUT_HITOLO) X(TASK_OUT_TOGGLE) X(TASK_OUT_NONE) X(TASK_OWNS_PIN) X(TASK_RELEASED) X(TASK_EACH) X(TASK_P1) \
    X(PRIO_CLR_SET) X(PRIO_OUT_CLR) X(PRIO_OUT_SET) X(PRIO_ALL) X(PRIO_OUT_NONE) X(IN_LOTOHI) X(IN_HITOLO) X(IN_TOGGLE) X(IN_NONE) X(IN_OFF) \
    X(IN_EACH) X(IN_OVERRIDES_DIR) X(IRQ_BITS) X(MASK_RD) X(IN_AT_CONFIG)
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
#define P0      0x50000000u
#define P1      0x50000300u
#define OUT(p)        R32((p) + 0x504)
#define OUTSET(p)     R32((p) + 0x508)
#define OUTCLR(p)     R32((p) + 0x50C)
#define IN(p)         R32((p) + 0x510)
#define DIR(p)        R32((p) + 0x514)
#define DIRSET(p)     R32((p) + 0x518)
#define DIRCLR(p)     R32((p) + 0x51C)
#define LATCH(p)      R32((p) + 0x520)
#define DETECTMODE(p) R32((p) + 0x524)
#define CNF(p, n)     R32((p) + 0x700 + 4 * (n))
/* PIN_CNF: DIR bit 0, INPUT bit 1 (1 = buffer off), PULL 3:2, DRIVE 10:8, SENSE 17:16 */
enum { CNF_IN = 0, CNF_OUT = 1, CNF_NOBUF = 2, CNF_DOWN = 1 << 2, CNF_UP = 3 << 2, CNF_D0S1 = 4 << 8, CNF_S0D1 = 6 << 8, CNF_HIGH = 2 << 16, CNF_LOW = 3 << 16 };

#define GPIOTE  0x40006000u
#define T_OUT(c) (GPIOTE + 0x000 + 4 * (c))
#define T_SET(c) (GPIOTE + 0x030 + 4 * (c))
#define T_CLR(c) (GPIOTE + 0x060 + 4 * (c))
#define E_IN(c)  (GPIOTE + 0x100 + 4 * (c))
#define E_PORT   (GPIOTE + 0x17C)
#define INTENSET R32(GPIOTE + 0x304)
#define INTENCLR R32(GPIOTE + 0x308)
#define CONFIG(c) R32(GPIOTE + 0x510 + 4 * (c))
/* CONFIG: MODE 1:0, PSEL 12:8, PORT 13, POLARITY 17:16, OUTINIT 20 */
enum { NONE = 0, LOTOHI = 1 << 16, HITOLO = 2 << 16, TOGGLE = 3 << 16, INIT1 = 1 << 20, ON_P1 = 1 << 13 };
#define EVENT_ON(pin) (1u | (uint32_t)(pin) << 8)
#define TASK_ON(pin)  (3u | (uint32_t)(pin) << 8)
#define EGU0    0x40014000u

/* Pins that lead nowhere on Nordic's boards: P0.03, 04, 28, 29 and P1.10, 11. */
enum { A = 3, B = 4, C = 28, D = 29, Q = 10 };
static uint32_t level(uint32_t p, uint32_t n) { us(5); return IN(p) >> n & 1u; }
static void drive(uint32_t p, uint32_t n, uint32_t v) { if (v) OUTSET(p) = 1u << n; else OUTCLR(p) = 1u << n; us(5); }
/* one reading, and clear, of the PORT event */
static uint32_t port_event(void) { uint32_t e; us(5); e = ev(E_PORT); clr(E_PORT); return e; }
/* A and B low outputs with SENSE High, nothing latched, no event */
static void sense_ready(uint32_t mode)
{
    CNF(P0, A) = CNF_NOBUF; CNF(P0, B) = CNF_NOBUF; drive(P0, A, 0); drive(P0, B, 0); DETECTMODE(P0) = mode;
    CNF(P0, A) = CNF_OUT | CNF_HIGH; CNF(P0, B) = CNF_OUT | CNF_HIGH; us(5); LATCH(P0) = 0xFFFFFFFF; us(5); clr(E_PORT);
}
/* level of open pin C, by its pull resistor */
static void pull(uint32_t up) { CNF(P0, C) = up ? CNF_UP : CNF_DOWN; us(20); }
static uint32_t in_counts(uint32_t config)
{
    uint32_t up;
    CONFIG(0) = 0; pull(0); CONFIG(0) = config; us(5); clr(E_IN(0)); counter_on(); wire(0, E_IN(0), EVCOUNT);
    pull(1); up = counted(); pull(0); up = up << 4 | counted(); unwire(); CONFIG(0) = 0;
    return up;
}
static uint32_t in_flags(void) { uint32_t m = 0; for (uint32_t i = 0; i < 8; i++) m |= ev(E_IN(i)) << i; return m; }
/* Channel 0 on pin A in task mode at level init; one EGU event starts the tasks a, b and c (0 = none) in the same instant; the pin's level after that. */
static uint32_t together(uint32_t polarity, uint32_t init, uint32_t a, uint32_t b, uint32_t c)
{
    uint32_t v;
    CONFIG(0) = 0; CONFIG(0) = TASK_ON(A) | polarity | (init ? INIT1 : 0); us(5);
    wire(0, EGU0 + 0x100, a); wire2(0, b); if (c) wire(1, EGU0 + 0x100, c);
    GO(EGU0); v = level(P0, A); unwire(); CONFIG(0) = 0;
    return v;
}

/* P0.11, P0.12 and P0.24 are driven from outside (see "inputs"): edges at 20, 30 and 40 ms after power-up. Everything is set up long before. */
static void outside(void)
{
    CNF(P0, 11) = CNF_IN; CNF(P0, 12) = CNF_IN; CNF(P0, 24) = CNF_IN | CNF_HIGH;
    CONFIG(0) = EVENT_ON(11) | TOGGLE; CONFIG(1) = EVENT_ON(12) | LOTOHI; us(5); LATCH(P0) = 0xFFFFFFFF; clr(E_IN(0)); clr(E_IN(1)); clr(E_PORT);
    counter_on(); R32(TIMER3 + 0x540) = 1; R32(TIMER3 + 0x544) = 2;                       /* TIMER3 counts the edges of P0.11 and marks the first two */
    wire(0, E_IN(0), EVCOUNT); wire(1, TIMER3 + 0x140, CAP(0)); wire(2, TIMER3 + 0x144, CAP(1)); wire(3, E_IN(1), CAP(2)); wire(4, E_PORT, CAP(3));
    irq_unpend(6); INTENSET = 1u << 31;
    W(EXT_BEFORE) = (IN(P0) >> 11 & 3) | (IN(P0) >> 24 & 1) << 2;
    for (uint32_t i = 0; i < 50 && !ev(E_PORT); i++) us(1000);
    us(1000); W(EXT_AFTER) = (IN(P0) >> 11 & 3) | (IN(P0) >> 24 & 1) << 2;
    W(EXT_EDGES) = counted(); W(EXT_LOW_TICKS) = CAPV(1) - CAPV(0); W(EXT_RISE_TICKS) = CAPV(2) - CAPV(1); W(EXT_PORT_TICKS) = CAPV(3) - CAPV(1);
    W(EXT_LATCH) = LATCH(P0) >> 24 & 1; W(EXT_IRQ) = irq_pending(6);
    INTENCLR = 1u << 31; unwire(); CONFIG(0) = 0; CONFIG(1) = 0;
    CNF(P0, 11) = CNF_NOBUF; CNF(P0, 12) = CNF_NOBUF; CNF(P0, 24) = CNF_NOBUF; us(5); LATCH(P0) = 0xFFFFFFFF; clr(E_PORT); irq_unpend(6);
}

int main(void)
{
    uint32_t i, m, a;
    for (m = 0, i = 0; i < 32; i++) m += CNF(P0, i) == 2;
    for (i = 0; i < 16; i++) m += CNF(P1, i) == 2;
    W(RESET_CNF) = m;
    for (m = in_flags() | ev(E_PORT) | INTENSET, i = 0; i < 8; i++) m |= CONFIG(i);
    W(RESET_OTHERS) = m | OUT(P0) | DIR(P0) | LATCH(P0) | DETECTMODE(P0) | OUT(P1) | DIR(P1) | LATCH(P1) | DETECTMODE(P1);
    watch_on(); xtal_on();
    outside();

    /* registers */
    OUT(P0) = 0x30000018; W(OUT_RD) = OUT(P0); OUT(P0) = 0; OUTSET(P0) = 0x10000008; OUTSET(P0) = 0x20000010; W(OUTSET_RD) = OUTSET(P0);
    OUTCLR(P0) = 0x10000008; W(OUTCLR_RD) = OUTCLR(P0); OUT(P0) = 0;
    DIRSET(P0) = 1u << A; W(DIR_IN_CNF) = CNF(P0, A) & 1; DIRCLR(P0) = 1u << A; W(DIRCLR_RD) = (CNF(P0, A) & 1) | DIR(P0);
    CNF(P0, B) = CNF_OUT; W(CNF_IN_DIR) = DIR(P0) == 1u << B; CNF(P0, B) = CNF_NOBUF;

    /* levels */
    CNF(P0, A) = CNF_OUT; drive(P0, A, 1); W(LOOP_HIGH) = level(P0, A); drive(P0, A, 0); W(LOOP_LOW) = level(P0, A);
    CNF(P1, Q) = CNF_OUT; drive(P1, Q, 1); a = level(P1, Q) << 1; drive(P1, Q, 0); W(LOOP_P1) = a | level(P1, Q); CNF(P1, Q) = CNF_NOBUF;
    drive(P0, A, 1); CNF(P0, A) = CNF_OUT | CNF_NOBUF; W(IN_BUFFER_OFF) = level(P0, A); drive(P0, A, 0);
    pull(1); W(PULL_UP) = level(P0, C); pull(0); W(PULL_DOWN) = level(P0, C);
#define DRIVE(name, cnf) CNF(P0, C) = CNF_OUT | (cnf); drive(P0, C, 1); us(20); a = level(P0, C) << 1; drive(P0, C, 0); us(20); W(name) = a | level(P0, C);
    DRIVE(DRIVE_S0D1, CNF_S0D1 | CNF_UP) DRIVE(DRIVE_S0D1_DOWN, CNF_S0D1 | CNF_DOWN) DRIVE(DRIVE_D0S1, CNF_D0S1 | CNF_UP) DRIVE(DRIVE_D0S1_DOWN, CNF_D0S1 | CNF_DOWN)
    CNF(P0, C) = CNF_NOBUF;

    /* LATCH: always there, whatever DETECTMODE says */
    sense_ready(0); CNF(P0, D) = CNF_OUT; drive(P0, D, 0); drive(P0, D, 1); W(LATCH_NO_SENSE) = LATCH(P0); CNF(P0, D) = CNF_NOBUF; drive(P0, D, 0);
    drive(P0, A, 1); W(LATCH_SET) = LATCH(P0) == 1u << A;
    LATCH(P0) = 1u << A; us(5); W(LATCH_HELD) = LATCH(P0) >> A & 1;
    drive(P0, A, 0); W(LATCH_STAYS) = LATCH(P0) >> A & 1; LATCH(P0) = 0; us(5); W(LATCH_ZERO) = LATCH(P0) >> A & 1;
    LATCH(P0) = 1u << A; us(5); W(LATCH_CLEARED) = LATCH(P0);
    CNF(P0, A) = CNF_NOBUF; drive(P0, A, 1); CNF(P0, A) = CNF_OUT | CNF_LOW; us(5); LATCH(P0) = 1u << A; us(5); clr(E_PORT); m = LATCH(P0);
    drive(P0, A, 0); W(LATCH_LOW) = !m && LATCH(P0) == 1u << A; W(PORT_LOW) = port_event();

    /* PORT, DETECTMODE Default */
    sense_ready(0); drive(P0, A, 1); W(PORT_FIRST) = port_event(); W(PORT_HELD) = port_event();
    drive(P0, B, 1); W(PORT_SECOND_PIN) = port_event(); drive(P0, A, 0); drive(P0, B, 0); (void)port_event(); drive(P0, B, 1); W(PORT_AGAIN) = port_event();
    sense_ready(0); CNF(P0, A) = CNF_OUT; drive(P0, A, 1); clr(E_PORT); CNF(P0, A) = CNF_OUT | CNF_HIGH; W(PORT_LATE_SENSE) = port_event();
    sense_ready(0); drive(P1, Q, 0); CNF(P1, Q) = CNF_OUT | CNF_HIGH; us(5); LATCH(P1) = 0xFFFF; clr(E_PORT); drive(P1, Q, 1);
    W(LATCH_P1) = LATCH(P1); W(PORT_P1) = port_event(); drive(P1, Q, 0); CNF(P1, Q) = CNF_NOBUF; LATCH(P1) = 0xFFFF;

    /* PORT, DETECTMODE LDETECT */
    sense_ready(1); drive(P0, A, 1); W(LDET_FIRST) = port_event(); drive(P0, A, 0); drive(P0, B, 1); W(LDET_HOLDS) = port_event(); drive(P0, B, 0);
    LATCH(P0) = 1u << A; W(LDET_ONE_OF_TWO) = port_event(); LATCH(P0) = 1u << B; W(LDET_LAST) = port_event();
    sense_ready(1); drive(P0, A, 1); clr(E_PORT); LATCH(P0) = 1u << A; W(LDET_CLEAR_HELD) = port_event();
    sense_ready(0); drive(P0, A, 1); clr(E_PORT); LATCH(P0) = 1u << A; W(LDET_DEFAULT_CTRL) = port_event();
    drive(P0, A, 0); drive(P0, B, 0); CNF(P0, B) = CNF_NOBUF;

    /* GPIOTE tasks. Pin A keeps its input buffer, so IN shows what the channel drives. */
    CNF(P0, A) = CNF_IN;
    CONFIG(0) = TASK_ON(A) | LOTOHI | INIT1; a = level(P0, A) << 1; CONFIG(0) = 0; CONFIG(0) = TASK_ON(A) | LOTOHI; W(TASK_OUTINIT) = a | level(P0, A);
    GO(T_SET(0)); a = level(P0, A) << 1; GO(T_CLR(0)); W(TASK_SET_CLR) = a | level(P0, A);
    GO(T_OUT(0)); a = level(P0, A) << 1; GO(T_OUT(0)); W(TASK_OUT_LOTOHI) = a | level(P0, A); CONFIG(0) = 0;
    CONFIG(0) = TASK_ON(A) | HITOLO | INIT1; us(5); GO(T_OUT(0)); a = level(P0, A) << 1; GO(T_OUT(0)); W(TASK_OUT_HITOLO) = a | level(P0, A); CONFIG(0) = 0;
    CONFIG(0) = TASK_ON(A) | TOGGLE; for (a = 0, i = 0; i < 3; i++) { GO(T_OUT(0)); a = a << 1 | level(P0, A); } W(TASK_OUT_TOGGLE) = a; CONFIG(0) = 0;
    CONFIG(0) = TASK_ON(A) | NONE | INIT1; us(5); GO(T_OUT(0)); a = level(P0, A) << 1; GO(T_CLR(0)); us(5); GO(T_OUT(0)); W(TASK_OUT_NONE) = a | level(P0, A);
    GO(T_SET(0)); us(5); OUTCLR(P0) = 1u << A; DIRCLR(P0) = 1u << A; a = level(P0, A) << 1;
    GO(T_CLR(0)); us(5); CNF(P0, A) = CNF_OUT; OUTSET(P0) = 1u << A; W(TASK_OWNS_PIN) = a | level(P0, A);
    CONFIG(0) = 0; W(TASK_RELEASED) = level(P0, A); CNF(P0, A) = CNF_IN; OUTCLR(P0) = 1u << A;
    for (m = 0, i = 0; i < 8; i++) { CONFIG(i) = TASK_ON(A) | LOTOHI; GO(T_SET(i)); a = level(P0, A); GO(T_CLR(i)); m |= (a & ~level(P0, A)) << i; CONFIG(i) = 0; }
    W(TASK_EACH) = m;
    CNF(P1, Q) = CNF_IN; CONFIG(0) = TASK_ON(Q) | ON_P1 | LOTOHI; GO(T_SET(0)); a = level(P1, Q) << 1; GO(T_CLR(0)); W(TASK_P1) = a | level(P1, Q);
    CONFIG(0) = 0; CNF(P1, Q) = CNF_NOBUF;
    W(PRIO_CLR_SET) = together(LOTOHI, 1, T_SET(0), T_CLR(0), 0) << 1 | together(LOTOHI, 0, T_CLR(0), T_SET(0), 0);
    W(PRIO_OUT_CLR) = together(LOTOHI, 0, T_OUT(0), T_CLR(0), 0); W(PRIO_OUT_SET) = together(HITOLO, 1, T_SET(0), T_OUT(0), 0);
    W(PRIO_ALL) = together(LOTOHI, 0, T_SET(0), T_CLR(0), T_OUT(0));
    W(PRIO_OUT_NONE) = together(NONE, 1, T_OUT(0), T_CLR(0), 0) << 1 | together(NONE, 0, T_OUT(0), T_SET(0), 0);
    CNF(P0, A) = CNF_NOBUF;

    /* GPIOTE events on pin C */
    W(IN_LOTOHI) = in_counts(EVENT_ON(C) | LOTOHI); W(IN_HITOLO) = in_counts(EVENT_ON(C) | HITOLO); W(IN_TOGGLE) = in_counts(EVENT_ON(C) | TOGGLE);
    W(IN_NONE) = in_counts(EVENT_ON(C) | NONE); W(IN_OFF) = in_counts((EVENT_ON(C) & ~3u) | TOGGLE);
    irq_unpend(6);
    for (m = 0, a = 0, i = 0; i < 9; i++) {
        uint32_t bit = i < 8 ? 1u << i : 1u << 31, other, own;
        pull(0); if (i < 8) CONFIG(i) = EVENT_ON(C) | LOTOHI; else CNF(P0, A) = CNF_OUT | CNF_HIGH;
        us(5); for (uint32_t k = 0; k < 8; k++) clr(E_IN(k));
        clr(E_PORT); if (i < 8) pull(1); else drive(P0, A, 1);
        if (i < 8 && in_flags() == 1u << i) a |= 1u << i;
        INTENSET = 0x800000FFu & ~bit; us(1); other = irq_pending(6); INTENCLR = 0xFFFFFFFF; irq_unpend(6);
        INTENSET = bit; us(1); own = irq_pending(6); INTENCLR = 0xFFFFFFFF;
        if (i < 8) CONFIG(i) = 0;
        for (uint32_t k = 0; k < 8; k++) clr(E_IN(k));
        clr(E_PORT); irq_unpend(6); if (own && !other) m |= 1u << i;
    }
    W(IN_EACH) = a; W(IRQ_BITS) = m; drive(P0, A, 0); CNF(P0, A) = CNF_NOBUF;
    INTENSET = 0x800000FF; W(MASK_RD) = INTENSET; INTENCLR = 0xFFFFFFFF;
    CONFIG(0) = EVENT_ON(C) | LOTOHI; OUTSET(P0) = 1u << C; CNF(P0, C) = CNF_OUT | CNF_DOWN; us(20); W(IN_OVERRIDES_DIR) = level(P0, C);
    CONFIG(0) = 0; CNF(P0, C) = CNF_NOBUF; OUTCLR(P0) = 1u << C;
    pull(1); clr(E_IN(0)); CONFIG(0) = EVENT_ON(C) | LOTOHI; us(20); W(IN_AT_CONFIG) = ev(E_IN(0)); CONFIG(0) = 0;
    done();
    return 0;
}
