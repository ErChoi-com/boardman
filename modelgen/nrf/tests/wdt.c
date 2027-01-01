/* WDT (wdt.html): configuration and its lock, reload requests, the time-out, the delay before the reset, sleep, and what each reset leaves. The chip is reset
   five times; DONE appears only in the sixth boot, after about a second. */
#define WORDS(X) \
    X(RESET_CRV) X(RESET_RREN) X(RESET_CONFIG) X(RESET_REQSTATUS) X(RESET_OTHERS) X(MASK_RD) X(MASK_CLR) X(RUNNING) X(LOCKED_CRV) X(LOCKED_RREN) \
    X(LOCKED_CONFIG) X(REQ_NONE_FED) X(REQ_ONE_FED) X(REQ_WRONG_VALUE) X(REQ_OFF_REGISTER) X(REQ_ALL_FED) X(FED_ALIVE) X(TIMEOUT_TICKS) X(TIMEOUT_IRQ) \
    X(RESET_DELAY_TICKS) X(DOG_RESET) X(DOG_REASON) X(DOG_REGS_BACK) X(DOG_CONFIGURABLE) X(DOG_GPREGRET) X(REASON_CUMULATIVE) X(REASON_ONE_CLEARED) \
    X(SLEEP_ALIVE) X(SLEEP_AWAKE_TICKS) X(SLEEP_REASON) X(SOFT_RUNSTATUS) X(SOFT_CRV) X(SOFT_THEN_DOG) X(SOFT_THEN_REASON) X(LFCLK_FORCED)
/* nrf_test.h declares every IRQ<n>_Handler weak in this same file, which the compiler then refuses to see defined. The function-like macro renames only
   that declaration; the vector table still takes the handler below. */
void IRQ16_Handler(void);
#define IRQ16_Handler(x) spare16_(x)
void IRQ26_Handler(void);
#define IRQ26_Handler(x) spare26_(x)
#include "nrf_test.h"
#undef IRQ16_Handler
#undef IRQ26_Handler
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
/* The result words are wiped by every start, so a test that goes through resets collects its words here and hands them over in its last boot. PS 5.3: the RAM
   is never reset (its content may be corrupted by some resets; the magic words would show that, and the test would begin again). Nothing clears .bss. */
static struct { uint32_t magic, phase, timeouts, antimagic, boots, w[W_COUNT]; } keep __attribute__((section(".bss.keep")));
#define K(n) keep.w[W_##n]
#define KEEP_MAGIC 0x6B656570u
static inline void sync_keep(void) { __asm volatile("dsb" ::: "memory"); }
__attribute__((noreturn)) static void finish(void);
static uint32_t boot_phase(void)
{
    if (keep.magic != KEEP_MAGIC || keep.antimagic != ~KEEP_MAGIC) {
        keep.phase = 0; keep.timeouts = 0; keep.boots = 0;
        for (uint32_t i = 0; i < W_COUNT; i++) keep.w[i] = 0;
        keep.magic = KEEP_MAGIC; keep.antimagic = ~KEEP_MAGIC;
    }
    sync_keep();
    if (++keep.boots > 12) finish();                  /* resets that no phase asked for: end with what there is */
    return keep.phase;
}
static void next_phase(uint32_t n) { keep.timeouts += RESULTS[W_TIMEOUTS]; RESULTS[W_TIMEOUTS] = 0; keep.phase = n; sync_keep(); }
__attribute__((noreturn)) static void finish(void)
{
    for (uint32_t i = W_TIMEOUTS + 1; i < W_COUNT; i++) RESULTS[i] = keep.w[i];
    RESULTS[W_TIMEOUTS] += keep.timeouts; keep.magic = 0; sync_keep();
    done();
    for (;;) __asm volatile("wfe");
}
/* SYSRESETREQ; if the chip takes no notice the test ends with what it has */
__attribute__((noreturn)) static void soft_reset(uint32_t phase)
{ next_phase(phase); R32(0xE000ED0C) = 0x05FA0004; SYNC(); us(1000); finish(); }

#define WDT        0x40010000u
#define START()    GO(WDT + 0x000)
#define TIMEOUT    (WDT + 0x100)
#define INTENSET   R32(WDT + 0x304)
#define INTENCLR   R32(WDT + 0x308)
#define RUNSTATUS  R32(WDT + 0x400)
#define REQSTATUS  R32(WDT + 0x404)
#define CRV        R32(WDT + 0x504)
#define RREN       R32(WDT + 0x508)
#define CONFIG     R32(WDT + 0x50C)
#define FEED(n)    (R32(WDT + 0x600 + 4 * (n)) = 0x6E524635u)
#define RESETREAS  R32(CLOCK + 0x400)
#define GPREGRET   R32(CLOCK + 0x51C)
enum { RUN_ONE = 0, AFTER_ONE, RUN_SLEEP, AFTER_SLEEP, AFTER_SOFT, LAST };

static volatile uint32_t woken;
static uint32_t last_feed, slept;                       /* set before use: .bss isn't cleared */

/* The handler writes down the time until the reset takes the chip away. */
void IRQ16_Handler(void)
{
    uint32_t t = CAPV(0);
    if (keep.phase == AFTER_ONE) {
        K(TIMEOUT_IRQ)++; K(TIMEOUT_TICKS) = t - last_feed;
        FEED(0); FEED(1); clr(TIMEOUT);                 /* too late */
        for (uint32_t i = 0; i < 100000; i++) { K(RESET_DELAY_TICKS) = now() - t; sync_keep(); }
    } else {
        K(SLEEP_AWAKE_TICKS) = t - last_feed - slept; sync_keep();
        for (uint32_t i = 0; i < 100000; i++) (void)now();
    }
    finish();                                           /* no reset came */
}
void IRQ26_Handler(void) { clr(TIMER3 + 0x140); woken = 1; SYNC(); }

/* TIMER3 wakes the CPU once, after n microseconds (IRQ26 sets woken). */
static void alarm(uint32_t n)
{
    GO(TIMER3 + 0x004); R32(TIMER3 + 0x508) = 3; R32(TIMER3 + 0x510) = 4; GO(TIMER3 + 0x00C); R32(TIMER3 + 0x540) = n; R32(TIMER3 + 0x200) = 1u << 8;
    clr(TIMER3 + 0x140); R32(TIMER3 + 0x304) = 1u << 16; woken = 0; irq_unpend(26); irq_on(26); GO(TIMER3);
}
static void sleep(void) { while (!woken) __asm volatile("dsb\n wfi"); }
/* Until the reset, but 400 ms at most; TIMEOUT's moment goes to TIMER4 CC[0]. */
static void wait_for_end(uint32_t asleep)
{
    if (asleep) { alarm(400000); sleep(); } else for (uint32_t i = 0; i < 400; i++) us(1000);
    finish();
}
static void clocks(void) { watch_on(); xtal_on(); wire(0, TIMEOUT, CAP(0)); }

int main(void)
{
    uint32_t i, a;
    switch (boot_phase()) {
    case RUN_ONE:
        K(RESET_CRV) = CRV; K(RESET_RREN) = RREN; K(RESET_CONFIG) = CONFIG; K(RESET_REQSTATUS) = REQSTATUS;
        K(RESET_OTHERS) = RUNSTATUS | ev(TIMEOUT) | INTENSET;
        clocks(); GPREGRET = 0x77; RESETREAS = 0xFFFFFFFF;
        INTENSET = 1; K(MASK_RD) = INTENSET; INTENCLR = 1; K(MASK_CLR) = INTENSET;
        CRV = 3276; RREN = 3; START(); us(3000);
        K(RUNNING) = RUNSTATUS; K(LFCLK_FORCED) = R32(CLOCK + 0x418);
        CRV = 100; RREN = 1; CONFIG = 0; us(100); K(LOCKED_CRV) = CRV; K(LOCKED_RREN) = RREN; K(LOCKED_CONFIG) = CONFIG;
        K(REQ_NONE_FED) = REQSTATUS; FEED(0); us(200); K(REQ_ONE_FED) = REQSTATUS;
        R32(WDT + 0x604) = 0x12345678; us(200); K(REQ_WRONG_VALUE) = REQSTATUS; FEED(2); us(200); K(REQ_OFF_REGISTER) = REQSTATUS;
        FEED(1); us(200); K(REQ_ALL_FED) = REQSTATUS;
        for (i = 0; i < 4; i++) { us(60000); FEED(0); FEED(1); last_feed = now(); }
        K(FED_ALIVE) = ev(TIMEOUT);
        us(50000); FEED(0);                             /* not enough: RR[1] is still open */
        next_phase(AFTER_ONE); irq_unpend(16); INTENSET = 1; irq_on(16);
        wait_for_end(1);
        break;
    case AFTER_ONE:
        K(DOG_RESET) = 1; K(DOG_REASON) = RESETREAS; K(DOG_GPREGRET) = GPREGRET;
        K(DOG_REGS_BACK) = CRV == 0xFFFFFFFF && RREN == 1 && CONFIG == 1 && RUNSTATUS == 0;
        CRV = 0x1234; K(DOG_CONFIGURABLE) = CRV;
        watch_on(); soft_reset(RUN_SLEEP);
        break;
    case RUN_SLEEP:
        K(REASON_CUMULATIVE) = RESETREAS; RESETREAS = 2; K(REASON_ONE_CLEARED) = RESETREAS;
        clocks(); CONFIG = 0; CRV = 1638; RREN = 1; START(); us(3000);      /* 50 ms, paused while the CPU sleeps */
        FEED(0); last_feed = now(); us(10000);
        a = now(); alarm(120000); sleep();
        slept = now() - a; K(SLEEP_ALIVE) = ev(TIMEOUT);
        next_phase(AFTER_SLEEP); irq_unpend(16); INTENSET = 1; irq_on(16);
        wait_for_end(0);
        break;
    case AFTER_SLEEP:
        K(SLEEP_REASON) = RESETREAS; RESETREAS = 0xFFFFFFFF;
        watch_on(); CRV = 3276; START(); us(3000); soft_reset(AFTER_SOFT);  /* still running when the soft reset comes */
        break;
    case AFTER_SOFT:
        K(SOFT_RUNSTATUS) = RUNSTATUS; K(SOFT_CRV) = CRV;
        watch_on(); next_phase(LAST); wait_for_end(0);
        break;
    default:
        K(SOFT_THEN_DOG) = 1; K(SOFT_THEN_REASON) = RESETREAS; RESETREAS = 0xFFFFFFFF;
        finish();
    }
    finish();
}
