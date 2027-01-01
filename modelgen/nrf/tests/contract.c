/* The contract every block shares (PS 6.1): a task acts, an event sets and clears, one interrupt mask behind INTENSET/INTENCLR, interrupt = event AND mask,
   NVIC level behaviour, shortcuts. Tried on EGU0, TIMER1, RTC1, RNG, TEMP, ECB and CLOCK. */
#define WORDS(X) \
    X(EGU_EV_RESET) X(EGU_MASK_RESET) X(EGU_EV_SET) X(EGU_RUNS_MASK_OFF) X(EGU_MASK_RD_SET) X(EGU_MASK_RD_CLR) X(EGU_RUNS_MASK_LATE) X(EGU_EV_CLEARED) \
    X(EGU_MASK_ZERO) X(EGU_RUNS_EVENT) X(EGU_MASK_CLR) X(EGU_RUNS_AFTER_CLR) X(EGU_EV_AFTER_CLR) X(TIMER_EV_RESET) X(TIMER_MASK_RESET) X(TIMER_EV_SET) \
    X(TIMER_RUNS_MASK_OFF) X(TIMER_MASK_RD_SET) X(TIMER_MASK_RD_CLR) X(TIMER_RUNS_MASK_LATE) X(TIMER_EV_CLEARED) X(TIMER_MASK_ZERO) \
    X(TIMER_RUNS_EVENT) X(TIMER_MASK_CLR) X(TIMER_RUNS_AFTER_CLR) X(TIMER_EV_AFTER_CLR) X(RTC_EV_RESET) X(RTC_MASK_RESET) X(RTC_EV_SET) \
    X(RTC_RUNS_MASK_OFF) X(RTC_MASK_RD_SET) X(RTC_MASK_RD_CLR) X(RTC_RUNS_MASK_LATE) X(RTC_EV_CLEARED) X(RTC_MASK_ZERO) X(RTC_RUNS_EVENT) \
    X(RTC_MASK_CLR) X(RTC_RUNS_AFTER_CLR) X(RTC_EV_AFTER_CLR) X(RNG_EV_RESET) X(RNG_MASK_RESET) X(RNG_EV_SET) X(RNG_RUNS_MASK_OFF) X(RNG_MASK_RD_SET) \
    X(RNG_MASK_RD_CLR) X(RNG_RUNS_MASK_LATE) X(RNG_EV_CLEARED) X(RNG_MASK_ZERO) X(RNG_RUNS_EVENT) X(RNG_MASK_CLR) X(RNG_RUNS_AFTER_CLR) \
    X(RNG_EV_AFTER_CLR) X(TEMP_EV_RESET) X(TEMP_MASK_RESET) X(TEMP_EV_SET) X(TEMP_RUNS_MASK_OFF) X(TEMP_MASK_RD_SET) X(TEMP_MASK_RD_CLR) \
    X(TEMP_RUNS_MASK_LATE) X(TEMP_EV_CLEARED) X(TEMP_MASK_ZERO) X(TEMP_RUNS_EVENT) X(TEMP_MASK_CLR) X(TEMP_RUNS_AFTER_CLR) X(TEMP_EV_AFTER_CLR) \
    X(ECB_EV_RESET) X(ECB_MASK_RESET) X(ECB_EV_SET) X(ECB_RUNS_MASK_OFF) X(ECB_MASK_RD_SET) X(ECB_MASK_RD_CLR) X(ECB_RUNS_MASK_LATE) X(ECB_EV_CLEARED) \
    X(ECB_MASK_ZERO) X(ECB_RUNS_EVENT) X(ECB_MASK_CLR) X(ECB_RUNS_AFTER_CLR) X(ECB_EV_AFTER_CLR) X(CLOCK_EV_RESET) X(CLOCK_MASK_RESET) X(CLOCK_EV_SET) \
    X(CLOCK_RUNS_MASK_OFF) X(CLOCK_MASK_RD_SET) X(CLOCK_MASK_RD_CLR) X(CLOCK_RUNS_MASK_LATE) X(CLOCK_EV_CLEARED) X(CLOCK_MASK_ZERO) \
    X(CLOCK_RUNS_EVENT) X(CLOCK_MASK_CLR) X(CLOCK_RUNS_AFTER_CLR) X(CLOCK_EV_AFTER_CLR) X(MASK_TWO_BITS) X(MASK_ONE_LEFT) X(MASK_INTEN_RD) \
    X(MASK_INTEN_WR) X(REENTRY_RUNS) X(TWO_EVENTS_RUNS) X(PEND_LINE_HIGH) X(UNPEND_LINE_HIGH) X(PEND_AFTER_EVENT_CLEAR) X(UNPEND_LINE_LOW) \
    X(EVENT_WHILE_SET) X(SHORT_TIMER_STOPS_AT) X(SHORT_TIMER_OFF) X(SHORT_RNG_ONE) X(SHORT_RNG_OFF) X(TASK_ZERO) X(TASK_READ) X(EVENT_WRITTEN_1_IRQ) \
    X(EVENT_WRITTEN_1_PPI)
/* nrf_test.h declares every IRQ<n>_Handler weak in this same file, which the compiler then refuses to see defined. The function-like macro renames only
   that declaration; the vector table still takes the handler below. */
void IRQ0_Handler(void);
#define IRQ0_Handler(x) spare0_(x)
void IRQ9_Handler(void);
#define IRQ9_Handler(x) spare9_(x)
void IRQ12_Handler(void);
#define IRQ12_Handler(x) spare12_(x)
void IRQ13_Handler(void);
#define IRQ13_Handler(x) spare13_(x)
void IRQ14_Handler(void);
#define IRQ14_Handler(x) spare14_(x)
void IRQ17_Handler(void);
#define IRQ17_Handler(x) spare17_(x)
void IRQ20_Handler(void);
#define IRQ20_Handler(x) spare20_(x)
#include "nrf_test.h"
#undef IRQ0_Handler
#undef IRQ9_Handler
#undef IRQ12_Handler
#undef IRQ13_Handler
#undef IRQ14_Handler
#undef IRQ17_Handler
#undef IRQ20_Handler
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
#define EGU0   0x40014000u
#define TIMER1 0x40009000u
#define RTC1   0x40011000u
#define RNG    0x4000D000u
#define TEMP   0x4000C000u
#define ECB    0x4000E000u

/* The seven blocks: where the event is, its bit in INTENSET, its interrupt (PS 6.1: the peripheral's ID). */
enum { EGU_, TIMER_, RTC_, RNG_, TEMP_, ECB_, CLOCK_, BLOCKS };
static const struct { uint32_t base, event, bit; int irq; } B[BLOCKS] = {
    { EGU0,   0x100, 1u,       20 }, { TIMER1, 0x140, 1u << 16, 9 }, { RTC1, 0x140, 1u << 16, 17 }, { RNG, 0x100, 1u, 13 },
    { TEMP,   0x100, 1u,       12 }, { ECB,    0x100, 1u,       14 }, { CLOCK, 0x100, 1u,       0 },
};
static volatile uint32_t runs[BLOCKS], leave_set;
static uint32_t ecb_block[12] __attribute__((aligned(4)));

static void handler(int b)
{
    runs[b]++;
    if (leave_set) leave_set--;
    else clr(B[b].base + B[b].event);
    if (b == EGU_) clr(EGU0 + 0x104);
    if (runs[b] > 40) irq_off(B[b].irq);          /* a line that never drops must not hang the test */
    SYNC();
}
void IRQ0_Handler(void)  { handler(CLOCK_); }
void IRQ9_Handler(void)  { handler(TIMER_); }
void IRQ12_Handler(void) { handler(TEMP_); }
void IRQ13_Handler(void) { handler(RNG_); }
void IRQ14_Handler(void) { handler(ECB_); }
void IRQ17_Handler(void) { handler(RTC_); }
void IRQ20_Handler(void) { handler(EGU_); }

/* Make the block's event happen once. */
static void fire(int b)
{
    switch (b) {
    case EGU_:   GO(EGU0); break;
    case TIMER_: GO(TIMER1 + 0x00C); GO(TIMER1); break;                                  /* to CC[0], then the short stops it */
    case RTC_:   R32(RTC1 + 0x540) = (R32(RTC1 + 0x504) + 3) & 0xFFFFFF; break;
    case CLOCK_: GO(CLOCK + 0x004); us(100); GO(CLOCK); break;
    default:     GO(B[b].base); break;
    }
}
#define EV(b)   R32(B[b].base + B[b].event)
#define SETM(b) R32(B[b].base + 0x304)
#define CLRM(b) R32(B[b].base + 0x308)
#define TRY(P) do { int b = P##_; \
    clr(B[b].base + B[b].event); irq_unpend(B[b].irq); irq_on(B[b].irq); \
    fire(b); WAIT(EV(b)); us(5); W(P##_EV_SET) = EV(b); W(P##_RUNS_MASK_OFF) = runs[b]; \
    SETM(b) = B[b].bit; SYNC(); us(5); W(P##_MASK_RD_SET) = SETM(b); W(P##_MASK_RD_CLR) = CLRM(b); \
    W(P##_RUNS_MASK_LATE) = runs[b]; W(P##_EV_CLEARED) = EV(b); \
    SETM(b) = 0; CLRM(b) = 0; W(P##_MASK_ZERO) = SETM(b); \
    fire(b); WAIT(runs[b] >= 2); us(5); W(P##_RUNS_EVENT) = runs[b]; \
    CLRM(b) = B[b].bit; W(P##_MASK_CLR) = SETM(b); clr(B[b].base + B[b].event); \
    fire(b); WAIT(EV(b)); us(5); W(P##_RUNS_AFTER_CLR) = runs[b]; W(P##_EV_AFTER_CLR) = EV(b); \
    irq_off(B[b].irq); clr(B[b].base + B[b].event); irq_unpend(B[b].irq); } while (0)
#define AT_RESET(P) do { W(P##_EV_RESET) = EV(P##_); W(P##_MASK_RESET) = SETM(P##_); } while (0)

int main(void)
{
    AT_RESET(EGU); AT_RESET(TIMER); AT_RESET(RNG); AT_RESET(TEMP); AT_RESET(ECB); AT_RESET(CLOCK);
    for (int i = 0; i < BLOCKS; i++) runs[i] = 0;
    leave_set = 0;
    for (int i = 0; i < 12; i++) ecb_block[i] = 0;
    watch_on(); counter_on(); xtal_on();

    TRY(EGU);

    R32(TIMER1 + 0x504) = 0; R32(TIMER1 + 0x508) = 0; R32(TIMER1 + 0x510) = 4;            /* 1 MHz */
    R32(TIMER1 + 0x540) = 10; R32(TIMER1 + 0x200) = 1u << 8;                              /* COMPARE[0]>STOP */
    TRY(TIMER);

    clr(CLOCK + 0x104); R32(CLOCK + 0x518) = 0; GO(CLOCK + 0x008); WAIT(ev(CLOCK + 0x104)); /* LFCLK from the RC */
    AT_RESET(RTC);                                   /* not before: RTC registers may read wrong until LFCLK has run (erratum 20) */
    R32(RTC1 + 0x344) = 1u << 16; GO(RTC1); WAIT(R32(RTC1 + 0x504));
    TRY(RTC);
    GO(RTC1 + 0x004);

    R32(RNG + 0x200) = 1;                                                                  /* VALRDY>STOP */
    TRY(RNG);
    TRY(TEMP);
    R32(ECB + 0x504) = (uint32_t)ecb_block;
    TRY(ECB);
    TRY(CLOCK);

    /* one mask behind three registers */
    R32(EGU0 + 0x304) = 1u << 0; R32(EGU0 + 0x304) = 1u << 3; W(MASK_TWO_BITS) = R32(EGU0 + 0x304);
    R32(EGU0 + 0x308) = 1u << 0; W(MASK_ONE_LEFT) = R32(EGU0 + 0x308); W(MASK_INTEN_RD) = R32(EGU0 + 0x300);
    R32(EGU0 + 0x300) = 6; W(MASK_INTEN_WR) = R32(EGU0 + 0x304);
    R32(EGU0 + 0x300) = 0;

    /* a handler that leaves too early comes back */
    runs[EGU_] = 0; leave_set = 1; R32(EGU0 + 0x304) = 1; irq_on(20);
    GO(EGU0); us(20); W(REENTRY_RUNS) = runs[EGU_];
    /* two events, one interrupt */
    irq_off(20); SYNC(); runs[EGU_] = 0; R32(EGU0 + 0x304) = 3;
    GO(EGU0); GO(EGU0 + 4); us(5); irq_on(20); us(20); W(TWO_EVENTS_RUNS) = runs[EGU_];

    /* the NVIC's pending bit follows a level */
    irq_off(20); R32(EGU0 + 0x308) = 0xFFFF; R32(EGU0 + 0x304) = 1; irq_unpend(20);
    GO(EGU0); us(5); W(PEND_LINE_HIGH) = irq_pending(20);
    irq_unpend(20); us(5); W(UNPEND_LINE_HIGH) = irq_pending(20);
    clr(EGU0 + 0x100); us(5); W(PEND_AFTER_EVENT_CLEAR) = irq_pending(20);
    irq_unpend(20); us(5); W(UNPEND_LINE_LOW) = irq_pending(20);
    R32(EGU0 + 0x308) = 0xFFFF;

    /* an event happens although its register is still 1 */
    wire(0, EGU0 + 0x100, EVCOUNT);
    GO(EGU0); us(5); GO(EGU0); us(5); GO(EGU0); us(5); W(EVENT_WHILE_SET) = counted();
    unwire();

    /* shortcuts, each beside the same set-up without it */
    GO(TIMER1 + 0x004); GO(TIMER1 + 0x00C); clr(TIMER1 + 0x140); GO(TIMER1); WAIT(ev(TIMER1 + 0x140)); us(20);
    GO(TIMER1 + 0x044); SYNC(); W(SHORT_TIMER_STOPS_AT) = R32(TIMER1 + 0x544);
    R32(TIMER1 + 0x200) = 0; clr(TIMER1 + 0x140); GO(TIMER1 + 0x00C); GO(TIMER1); WAIT(ev(TIMER1 + 0x140)); us(20);
    GO(TIMER1 + 0x044); SYNC(); W(SHORT_TIMER_OFF) = R32(TIMER1 + 0x544); GO(TIMER1 + 0x004);
    counter_on(); wire(0, RNG + 0x100, EVCOUNT);
    GO(RNG); us(2000); W(SHORT_RNG_ONE) = counted();
    R32(RNG + 0x200) = 0; counter_on(); GO(RNG); us(2000); W(SHORT_RNG_OFF) = counted(); GO(RNG + 0x004);
    unwire();

    /* what the manual leaves open */
    clr(EGU0 + 0x108); R32(EGU0 + 0x008) = 0; us(5); W(TASK_ZERO) = ev(EGU0 + 0x108);
    W(TASK_READ) = R32(EGU0 + 0x008);
    irq_unpend(20); R32(EGU0 + 0x304) = 1u << 5; counter_on(); wire(0, EGU0 + 0x114, EVCOUNT);
    R32(EGU0 + 0x114) = 1; us(5); W(EVENT_WRITTEN_1_IRQ) = irq_pending(20); W(EVENT_WRITTEN_1_PPI) = counted();
    clr(EGU0 + 0x114); R32(EGU0 + 0x308) = 0xFFFF; irq_unpend(20);
    done();
    return 0;
}
