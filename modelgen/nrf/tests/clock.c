/* CLOCK (PS 5.4) and POWER (PS 5.3), one block at 0x40000000 with one interrupt: the crystal, the 32 kHz sources, calibration and its timer, reset reasons,
   retained registers, RAM power, sleep events. Runs through three soft resets; DONE appears only in the fourth boot. */
#define WORDS(X) \
    X(RESET_REGS) X(RESET_DEBOUNCE) X(RESET_REASON) X(RESET_RAM_POWER) X(HF_STATE_IDLE) X(HF_TIME) X(HF_TIME_DEBOUNCE) X(HF_RUN) X(HF_STAT) \
    X(HF_ONE_EVENT) X(HF_RUN_STOPPED) X(HF_SRC_STOPPED) X(HF_START_TWICE) X(LF_RC_TIME) X(LF_RC_RUN) X(LF_RC_STAT) X(LF_RC_COPY) X(LF_STOP_RUN) \
    X(LF_STOP_STATE) X(LF_COPY_BEFORE) X(LF_SRC_RD) X(LF_COPY_AFTER) X(LF_XTAL_MEANWHILE) X(LF_XTAL_TIME_MS) X(LF_XTAL_STAT) X(LF_SYNTH_STAT) \
    X(CAL_DONE) X(CAL_TIME) X(CT_STARTED) X(CT_TIME_MS) X(CT_RESTART) X(CT_STOPPED) X(CT_NO_TIMEOUT) X(CT_STOP_IDLE) X(CT_STOPS_ITSELF) X(MASK_RD) \
    X(IRQ_BITS) X(SLEEP_EVENTS) X(SLEEP_IRQ) X(GPREGRET_8BIT) X(DCDC_RD) X(RAM8_OFF) X(RAM8_ON) X(USB_STATUS) X(USB_DETECTED) X(USB_REMOVED) \
    X(USB_LOGIC) X(MAIN_SUPPLY) X(SREQ_REASON) X(SREQ_ZERO_WRITE) X(SREQ_OTHER_BIT) X(SREQ_CLEARED) X(SREQ_AGAIN) X(SREQ_CUMULATIVE) X(GPREGRET_KEPT) \
    X(SREQ_PERIPHERALS) X(SREQ_GPIO) X(SREQ_HFCLKRUN)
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

#define EGU0 0x40014000u
#define RTC1 0x40011000u
#define C(a) R32(CLOCK + (a))
enum { HFCLKSTART = 0x000, HFCLKSTOP = 0x004, LFCLKSTART = 0x008, LFCLKSTOP = 0x00C, CAL = 0x010, CTSTART = 0x014, CTSTOP = 0x018,
       HFCLKSTARTED = 0x100, LFCLKSTARTED = 0x104, DONE_ = 0x10C, CTTO = 0x110, CTSTARTED = 0x128, CTSTOPPED = 0x12C,
       SLEEPENTER = 0x114, SLEEPEXIT = 0x118, USBDETECTED = 0x11C, USBREMOVED = 0x120, INTENSET = 0x304, INTENCLR = 0x308,
       HFCLKRUN = 0x408, HFCLKSTAT = 0x40C, LFCLKRUN = 0x414, LFCLKSTAT = 0x418, LFCLKSRCCOPY = 0x41C, LFCLKSRC = 0x518, HFXODEBOUNCE = 0x528, CTIV = 0x538,
       RESETREAS = 0x400, USBREGSTATUS = 0x438, POFCON = 0x510, GPREGRET = 0x51C, GPREGRET2 = 0x520, DCDCEN = 0x578, DCDCEN0 = 0x580, MAINREGSTATUS = 0x640 };
#define RAMPOWER(n) (0x900u + 0x10u * (n))
static const struct { uint16_t event, bit; } E[6] = { { HFCLKSTARTED, 0 }, { LFCLKSTARTED, 1 }, { DONE_, 3 }, { CTTO, 4 }, { CTSTARTED, 10 }, { CTSTOPPED, 11 } };
#define ALL_BITS 0xC1Bu

/* up to ms milliseconds */
static uint32_t until(uint32_t event, uint32_t ms) { while (!C(event) && ms--) us(1000); return C(event); }
/* the time in 16 MHz ticks from a task to its event, both by PPI */
static uint32_t timed(uint32_t task, uint32_t event, uint32_t ms)
{
    clr(CLOCK + event); wire(0, EGU0 + 0x100, CLOCK + task); wire2(0, CAP(0)); wire(1, CLOCK + event, CAP(1));
    GO(EGU0); if (!until(event, ms)) RESULTS[W_TIMEOUTS]++;
    us(2); unwire();
    return CAPV(1) - CAPV(0);
}
/* event i is up: does its mask bit, and only its own, pend interrupt 0? */
static void probe(uint32_t i)
{
    uint32_t a;
    for (uint32_t k = 0; k < 6; k++) if (k != i) clr(CLOCK + E[k].event);
    C(INTENCLR) = 0xFFF; us(1); irq_unpend(0); C(INTENSET) = ALL_BITS & ~(1u << E[i].bit); us(1); a = irq_pending(0);
    C(INTENSET) = 1u << E[i].bit; us(1); if (!a && irq_pending(0)) K(IRQ_BITS) |= 1u << i;
    C(INTENCLR) = 0xFFF; us(1); irq_unpend(0);
}

static void at_power_up(void)
{
    uint32_t m, i;
    for (m = 0, i = 0; i < 6; i++) m |= C(E[i].event);
    K(RESET_REGS) = m | C(INTENSET) | C(HFCLKRUN) | C(LFCLKRUN) | C(LFCLKSTAT) | C(LFCLKSRCCOPY) | C(LFCLKSRC) | C(CTIV) | C(POFCON) | C(GPREGRET)
                  | C(GPREGRET2) | C(DCDCEN) | C(DCDCEN0);
    K(RESET_DEBOUNCE) = C(HFXODEBOUNCE); K(RESET_REASON) = C(RESETREAS); K(HF_STATE_IDLE) = C(HFCLKSTAT);
    for (m = 0, i = 0; i < 9; i++) m |= (uint32_t)(C(RAMPOWER(i)) == 0xFFFF) << i;
    K(RESET_RAM_POWER) = m; K(IRQ_BITS) = 0;
}
static void crystal(void)
{
    K(HF_TIME) = timed(HFCLKSTART, HFCLKSTARTED, 20); K(HF_RUN) = C(HFCLKRUN); K(HF_STAT) = C(HFCLKSTAT); probe(0);
    clr(CLOCK + HFCLKSTARTED); us(1000); K(HF_ONE_EVENT) = C(HFCLKSTARTED);
    GO(CLOCK + HFCLKSTART); us(1000); K(HF_START_TWICE) = C(HFCLKSTARTED);
    GO(CLOCK + HFCLKSTOP); us(100); K(HF_RUN_STOPPED) = C(HFCLKRUN); K(HF_SRC_STOPPED) = C(HFCLKSTAT) & 1;
    C(HFXODEBOUNCE) = 0x40; K(HF_TIME_DEBOUNCE) = timed(HFCLKSTART, HFCLKSTARTED, 20);
    GO(CLOCK + HFCLKSTOP); us(100); C(HFXODEBOUNCE) = 0x10; (void)timed(HFCLKSTART, HFCLKSTARTED, 20);      /* stays on from here */
}
static void stop_lf(void) { GO(CLOCK + LFCLKSTOP); us(1000); clr(CLOCK + LFCLKSTARTED); }
static void low_clock(void)
{
    uint32_t t;
    C(LFCLKSRC) = 0; K(LF_RC_TIME) = timed(LFCLKSTART, LFCLKSTARTED, 50); K(LF_RC_RUN) = C(LFCLKRUN); K(LF_RC_STAT) = C(LFCLKSTAT);
    K(LF_RC_COPY) = C(LFCLKSRCCOPY); probe(1);

    t = now(); clr(CLOCK + DONE_); GO(CLOCK + CAL); K(CAL_DONE) = until(DONE_, 500); K(CAL_TIME) = (now() - t) / 16; probe(2);
    C(CTIV) = 1; clr(CLOCK + CTSTARTED); clr(CLOCK + CTTO); clr(CLOCK + CTSTOPPED);
    K(CT_TIME_MS) = timed(CTSTART, CTTO, 500) / 16000; K(CT_STARTED) = C(CTSTARTED); probe(3);
    clr(CLOCK + CTTO); for (t = 0; t < 300; t++) us(1000);
    K(CT_STOPS_ITSELF) = C(CTTO);
    clr(CLOCK + CTSTOPPED); GO(CLOCK + CTSTOP); K(CT_STOP_IDLE) = until(CTSTOPPED, 5);
    clr(CLOCK + CTSTARTED); GO(CLOCK + CTSTART); (void)until(CTSTARTED, 5); probe(4);
    clr(CLOCK + CTSTARTED); GO(CLOCK + CTSTART); K(CT_RESTART) = until(CTSTARTED, 5);
    clr(CLOCK + CTSTOPPED); GO(CLOCK + CTSTOP); K(CT_STOPPED) = until(CTSTOPPED, 5); probe(5);
    clr(CLOCK + CTTO); for (t = 0; t < 300; t++) us(1000);
    K(CT_NO_TIMEOUT) = C(CTTO);

    stop_lf(); K(LF_STOP_RUN) = C(LFCLKRUN); K(LF_STOP_STATE) = C(LFCLKSTAT) >> 16 & 1;
    C(LFCLKSRC) = 1; K(LF_SRC_RD) = C(LFCLKSRC); K(LF_COPY_BEFORE) = C(LFCLKSRCCOPY);
    t = now(); GO(CLOCK + LFCLKSTART); us(1); GO(RTC1); us(20000); K(LF_COPY_AFTER) = C(LFCLKSRCCOPY); K(LF_XTAL_MEANWHILE) = R32(RTC1 + 0x504) > 20;
    if (!until(LFCLKSTARTED, 1500)) RESULTS[W_TIMEOUTS]++;
    K(LF_XTAL_TIME_MS) = (now() - t) / 16000; K(LF_XTAL_STAT) = C(LFCLKSTAT);
    GO(RTC1 + 0x004); us(100); stop_lf();
    C(LFCLKSRC) = 2; GO(CLOCK + LFCLKSTART); if (!until(LFCLKSTARTED, 500)) RESULTS[W_TIMEOUTS]++;
    K(LF_SYNTH_STAT) = C(LFCLKSTAT); stop_lf();
}
static void power(void)
{
    C(INTENSET) = 0xFFF; K(MASK_RD) = C(INTENSET); C(INTENCLR) = 0xFFF; us(1); irq_unpend(0);

    /* sleep: interrupts are held back by PRIMASK, so TIMER3's only ends the WFI */
    __asm volatile("cpsid i");
    R32(TIMER3 + 0x508) = 3; R32(TIMER3 + 0x510) = 4; GO(TIMER3 + 0x00C); R32(TIMER3 + 0x540) = 200; R32(TIMER3 + 0x200) = 1u << 8;
    R32(TIMER3 + 0x304) = 1u << 16; irq_unpend(26); irq_on(26); clr(CLOCK + SLEEPENTER); clr(CLOCK + SLEEPEXIT);
    GO(TIMER3); for (uint32_t i = 0; i < 5 && !irq_pending(26); i++) __asm volatile("dsb\n wfi");
    us(5); K(SLEEP_EVENTS) = C(SLEEPENTER) | C(SLEEPEXIT) << 1;
    irq_off(26); R32(TIMER3 + 0x308) = 1u << 16; clr(TIMER3 + 0x140); irq_unpend(26); __asm volatile("cpsie i");
    irq_unpend(0); C(INTENSET) = 1u << 5; us(1); K(SLEEP_IRQ) = irq_pending(0); C(INTENCLR) = 0xFFF; us(1); irq_unpend(0);
    C(INTENSET) = 1u << 6; us(1); K(SLEEP_IRQ) |= irq_pending(0) << 1; C(INTENCLR) = 0xFFF; us(1); irq_unpend(0);

    C(GPREGRET) = 0x1A5; K(GPREGRET_8BIT) = C(GPREGRET);
    /* on for well under a microsecond: a board without the coils lives on its capacitors so long */
    C(DCDCEN) = 1; C(DCDCEN0) = 1; K(DCDC_RD) = C(DCDCEN) | C(DCDCEN0) << 1; C(DCDCEN) = 0; C(DCDCEN0) = 0;
    C(RAMPOWER(8) + 8) = 1u << 5; K(RAM8_OFF) = C(RAMPOWER(8)); C(RAMPOWER(8) + 4) = 1u << 5; K(RAM8_ON) = C(RAMPOWER(8));
    K(USB_STATUS) = C(USBREGSTATUS); K(USB_DETECTED) = C(USBDETECTED); K(USB_REMOVED) = C(USBREMOVED);
    K(USB_LOGIC) = C(USBREGSTATUS) != 2; K(MAIN_SUPPLY) = C(MAINREGSTATUS);
}

int main(void)
{
    switch (boot_phase()) {
    case 0:
        at_power_up(); watch_on(); crystal(); low_clock(); power();
        C(GPREGRET) = 0xA5; C(GPREGRET2) = 0x5A;                                       /* what a soft reset keeps, and what it doesn't */
        R32(EGU0 + 0x304) = 1; R32(TIMER2 + 0x540) = 0x1234; R32(TIMER2 + 0x510) = 7; C(INTENSET) = 1u << 1; R32(0x50000518) = 1u << 28;
        soft_reset(1);
    case 1:
        K(SREQ_REASON) = C(RESETREAS); K(GPREGRET_KEPT) = C(GPREGRET) | C(GPREGRET2) << 8; K(SREQ_HFCLKRUN) = C(HFCLKRUN);
        K(SREQ_PERIPHERALS) = R32(EGU0 + 0x304) | R32(TIMER2 + 0x540) | (R32(TIMER2 + 0x510) ^ 4) | C(INTENSET); K(SREQ_GPIO) = R32(0x50000514);
        C(RESETREAS) = 0; K(SREQ_ZERO_WRITE) = C(RESETREAS); C(RESETREAS) = 1; K(SREQ_OTHER_BIT) = C(RESETREAS);
        C(RESETREAS) = 4; K(SREQ_CLEARED) = C(RESETREAS);
        C(GPREGRET) = 0; C(GPREGRET2) = 0;
        watch_on(); soft_reset(2);
    case 2:
        K(SREQ_AGAIN) = C(RESETREAS); watch_on(); soft_reset(3);
    default:
        K(SREQ_CUMULATIVE) = C(RESETREAS); C(RESETREAS) = 4;
        finish();
    }
}
