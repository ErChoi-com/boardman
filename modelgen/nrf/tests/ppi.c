/* PPI (PS 6.16): channels, forks, groups, the delay, one-to-many, many-to-one, and the fixed channels that start at TIMER0 and RTC0. EGU events are the
   sources, TIMER3 counts tasks, TIMER4 captures moments at 16 MHz. */
#define WORDS(X) \
    X(RESET_CHEN) X(RESET_CHG) X(RESET_ENDS) X(CHENSET_RD) X(CHENCLR_RD) X(CHEN_ZERO) X(CHEN_WR) X(ENDS_RD) X(ON_COUNT) X(OFF_COUNT) X(ON_AGAIN) \
    X(LATE_ENABLE) X(EACH_CHANNEL) X(EACH_FORK) X(FORK_SKEW) X(FORK_ALONE) X(ONE_TO_EIGHT) X(ONE_TO_MANY_SKEW) X(MANY_TO_ONE) X(TWO_AT_ONCE) X(CHAIN) \
    X(DELAY_TICKS) X(SHORT_BEATS_PPI) X(NO_SHORT_CTRL) X(GRP_RD) X(GRP_EN) X(GRP_DIS) X(EACH_GROUP) X(GRP_EN_BY_PPI) X(GRP_DIS_BY_PPI) \
    X(EN_DIS_FROM_OFF) X(EN_DIS_FROM_ON) X(DIS_EN_SWAPPED) X(EN_DIS_ONE_GROUP) X(SELF_OFF) X(SELF_ON_FIRST) X(SELF_ON_NEXT) X(FIX_OFF_STATE) \
    X(FIX20_STATE) X(FIX21_STATE) X(FIX22_STATE) X(FIX22_EVENT) X(FIX28_STATE) X(FIX29_STATE) X(FIX30_BEFORE) X(FIX30_TIMER0) X(FIX31_BEFORE) \
    X(FIX31_TIMER0) X(FIX31_FORK)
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
#define EGU(n) (0x40014000u + 0x1000u * (n))
#define EGUT(n, i) (EGU(n) + 4u * (i))            /* TASKS_TRIGGER[i] */
#define EGUE(n, i) (EGU(n) + 0x100u + 4u * (i))   /* EVENTS_TRIGGERED[i] */
#define TIMER0 0x40008000u
#define RTC0   0x4000B000u
#define RADIO  0x40001000u
#define CHEN    R32(PPI + 0x500)
#define CHENSET R32(PPI + 0x504)
#define CHENCLR R32(PPI + 0x508)
#define CHG(n)  R32(PPI + 0x800 + 4 * (n))
#define EN(n)   (PPI + 0x000 + 8 * (n))
#define DIS(n)  (PPI + 0x004 + 8 * (n))

static uint32_t diff(uint32_t a, uint32_t b) { return a > b ? a - b : b - a; }
static void zap(uint32_t a) { GO(a); us(3); }      /* one EGU event, and time for it to get through */

/* ch 5 in groups 0 and 1, ch 6 in the DIS group 1, ch 7 in the EN group 0; one event starts both tasks */
static uint32_t conflict(uint32_t before, uint32_t tep, uint32_t fork)
{
    unwire(); CHG(0) = 1u << 5 | 1u << 7; CHG(1) = 1u << 5 | 1u << 6;
    for (uint32_t c = 5; c < 8; c++) { R32(PPI + 0x510 + 8 * c) = 0; R32(PPI + 0x514 + 8 * c) = 0; }
    wire(0, EGUE(0, 0), tep); wire2(0, fork);
    CHENSET = before; zap(EGUT(0, 0));
    return CHEN & 0xE0;
}
static void radio_off(void)
{ GO(RADIO + 0x010); us(50); clr(RADIO + 0x110); }
/* TIMER0: COMPARE[0] after 10 us, COMPARE[1] after 400 us, then stop */
static void timer0_shot(void)
{
    GO(TIMER0 + 0x004); GO(TIMER0 + 0x00C); clr(TIMER0 + 0x140); clr(TIMER0 + 0x144);
    R32(TIMER0 + 0x508) = 0; R32(TIMER0 + 0x510) = 4; R32(TIMER0 + 0x540) = 10; R32(TIMER0 + 0x544) = 400;
    R32(TIMER0 + 0x200) = 1u << 9; GO(TIMER0);
}
/* RTC0 COMPARE[0] comes 9 to 10 ticks (275 to 305 us, RC within 5 %) from now; returns 600 us from now. It doesn't look at RTC0 meanwhile: by erratum 179
   a real chip can send the PPI event twice if the CPU touches RTC registers at that moment. */
static void rtc0_shot(void)
{ clr(RTC0 + 0x140); R32(RTC0 + 0x540) = (R32(RTC0 + 0x504) + 10) & 0xFFFFFF; us(600); }

int main(void)
{
    uint32_t m, i;
    W(RESET_CHEN) = CHEN;
    for (m = 0, i = 0; i < 6; i++) m |= CHG(i);
    W(RESET_CHG) = m;
    for (m = 0, i = 0; i < 20; i++) m |= R32(PPI + 0x510 + 8 * i) | R32(PPI + 0x514 + 8 * i);
    for (i = 0; i < 32; i++) m |= R32(PPI + 0x910 + 4 * i);
    W(RESET_ENDS) = m;
    watch_on(); counter_on(); xtal_on();

    /* registers */
    CHENSET = 9; CHENSET = 1u << 31; W(CHENSET_RD) = CHENSET;
    CHENCLR = 8; W(CHENCLR_RD) = CHENCLR;
    CHENSET = 0; CHENCLR = 0; W(CHEN_ZERO) = CHEN;
    CHEN = 0x104; W(CHEN_WR) = CHEN; CHENCLR = 0xFFFFFFFF;
    R32(PPI + 0x510) = EGUE(0, 0); R32(PPI + 0x514) = EVCOUNT; R32(PPI + 0x910 + 4 * 31) = EGUT(1, 0);
    W(ENDS_RD) = R32(PPI + 0x510) == EGUE(0, 0) && R32(PPI + 0x514) == EVCOUNT && R32(PPI + 0x910 + 4 * 31) == EGUT(1, 0);
    R32(PPI + 0x910 + 4 * 31) = 0;

    /* on, off, on again; and a channel that comes on while the event register is still 1 */
    wire(0, EGUE(0, 0), EVCOUNT); zap(EGUT(0, 0)); W(ON_COUNT) = counted();
    CHENCLR = 1; counter_on(); clr(EGUE(0, 0)); zap(EGUT(0, 0)); W(OFF_COUNT) = counted();
    CHENSET = 1; us(3); W(LATE_ENABLE) = counted();
    zap(EGUT(0, 0)); W(ON_AGAIN) = counted();
    unwire();

    /* every free channel, every fork */
    for (m = 0, i = 0; i < 20; i++) {
        counter_on(); wire(i, EGUE(0, i % 16), EVCOUNT); zap(EGUT(0, i % 16)); if (counted() == 1) m |= 1u << i;
        unwire();
    }
    W(EACH_CHANNEL) = m;
    for (m = 0, i = 0; i < 20; i++) {
        counter_on(); clr(EGUE(1, 0)); wire2(i, EVCOUNT); wire(i, EGUE(0, 0), EGUT(1, 0)); zap(EGUT(0, 0));
        if (counted() == 1 && ev(EGUE(1, 0))) m |= 1u << i;
        unwire();
    }
    W(EACH_FORK) = m;
    wire(0, EGUE(0, 0), CAP(0)); wire2(0, CAP(1)); zap(EGUT(0, 0)); W(FORK_SKEW) = diff(CAPV(0), CAPV(1)); unwire();
    counter_on(); wire(0, EGUE(0, 0), 0); wire2(0, EVCOUNT); zap(EGUT(0, 0)); W(FORK_ALONE) = counted(); unwire();

    /* one event, many channels; many events, one task */
    for (i = 0; i < 8; i++) { clr(EGUE(1, i)); wire(i, EGUE(0, 0), EGUT(1, i)); }
    zap(EGUT(0, 0)); for (m = 0, i = 0; i < 16; i++) m |= ev(EGUE(1, i)) << i;
    W(ONE_TO_EIGHT) = m; unwire();
    for (i = 0; i < 4; i++) { CAPV(i) = 1000 * i; wire(3 * i, EGUE(0, 0), CAP(i)); }
    zap(EGUT(0, 0)); for (m = 0, i = 1; i < 4; i++) if (diff(CAPV(0), CAPV(i)) > m) m = diff(CAPV(0), CAPV(i));
    W(ONE_TO_MANY_SKEW) = m; unwire();
    counter_on(); for (i = 0; i < 4; i++) wire(i, EGUE(0, i), EVCOUNT);
    for (i = 0; i < 4; i++) zap(EGUT(0, i));
    W(MANY_TO_ONE) = counted(); unwire();
    counter_on(); wire(0, EGUE(0, 0), EVCOUNT); wire(1, EGUE(0, 0), EVCOUNT); zap(EGUT(0, 0)); W(TWO_AT_ONCE) = counted(); unwire();
    counter_on(); for (i = 0; i < 5; i++) wire(i, EGUE(i, 0), EGUT(i + 1, 0));
    wire(5, EGUE(5, 0), EVCOUNT); zap(EGUT(0, 0)); W(CHAIN) = counted(); unwire();

    /* one 16 MHz period from event to task; a shortcut is there first */
    R32(TIMER2 + 0x508) = 3; R32(TIMER2 + 0x510) = 0; R32(TIMER2 + 0x540) = 100;
    wire(0, TIMER2 + 0x140, TIMER2 + 0x044);
    GO(TIMER2); us(20); W(DELAY_TICKS) = R32(TIMER2 + 0x544);
    GO(TIMER2 + 0x004); GO(TIMER2 + 0x00C); R32(TIMER2 + 0x200) = 1u << 0 | 1u << 8; R32(TIMER2 + 0x544) = 0xFFFF;
    GO(TIMER2); us(20); W(SHORT_BEATS_PPI) = R32(TIMER2 + 0x544);
    R32(TIMER2 + 0x200) = 1u << 8; GO(TIMER2 + 0x00C); R32(TIMER2 + 0x544) = 0xFFFF;
    GO(TIMER2); us(20); W(NO_SHORT_CTRL) = R32(TIMER2 + 0x544);
    unwire();

    /* groups, by the CPU */
    CHG(0) = 0x80000003; W(GRP_RD) = CHG(0); CHENSET = 4;
    GO(EN(0)); us(1); W(GRP_EN) = CHEN; GO(DIS(0)); us(1); W(GRP_DIS) = CHEN; CHG(0) = 0;
    for (m = 0, i = 0; i < 6; i++) CHG(i) = 1u << (i + 8);
    for (i = 0; i < 6; i++) {
        uint32_t ok; CHENCLR = 0xFFFFFFFF;
        GO(EN(i)); us(1); ok = CHEN == 1u << (i + 8);
        CHENSET = 0x3F00; GO(DIS(i)); us(1); ok &= CHEN == (0x3F00u & ~(1u << (i + 8)));
        m |= ok << i;
    }
    W(EACH_GROUP) = m; CHENCLR = 0xFFFFFFFF; for (i = 0; i < 6; i++) CHG(i) = 0;

    /* groups, by other channels */
    CHG(2) = 1u << 4; R32(PPI + 0x510 + 32) = 0; R32(PPI + 0x514 + 32) = 0;
    wire(1, EGUE(0, 1), EN(2)); zap(EGUT(0, 1)); W(GRP_EN_BY_PPI) = CHEN;
    wire(2, EGUE(0, 2), DIS(2)); zap(EGUT(0, 2)); W(GRP_DIS_BY_PPI) = CHEN;
    unwire(); CHG(2) = 0;
    W(EN_DIS_FROM_OFF) = conflict(0, EN(0), DIS(1));
    W(EN_DIS_FROM_ON) = conflict(0xE0, EN(0), DIS(1));
    W(DIS_EN_SWAPPED) = conflict(0xE0, DIS(1), EN(0));
    unwire(); CHG(0) = 1u << 5; CHG(1) = 0;
    wire(0, EGUE(0, 0), DIS(0)); wire2(0, EN(0)); zap(EGUT(0, 0)); W(EN_DIS_ONE_GROUP) = CHEN & 0x20;
    unwire(); CHG(0) = 1;
    counter_on(); wire2(0, DIS(0)); wire(0, EGUE(0, 0), EVCOUNT);
    zap(EGUT(0, 0)); zap(EGUT(0, 0)); zap(EGUT(0, 0)); W(SELF_OFF) = counted();
    unwire(); CHG(0) = 2;
    counter_on(); wire(1, EGUE(0, 0), EVCOUNT); CHENCLR = 2; wire(0, EGUE(0, 0), EN(0));
    zap(EGUT(0, 0)); W(SELF_ON_FIRST) = i = counted(); zap(EGUT(0, 0)); W(SELF_ON_NEXT) = counted() - i;
    unwire(); CHG(0) = 0;

    /* fixed channels 20..22, 28..31; 23..27 start at RADIO events and belong to the radio and ccm tests */
    timer0_shot(); us(200); W(FIX_OFF_STATE) = R32(RADIO + 0x550);
    CHENSET = 1u << 20; timer0_shot(); us(200); W(FIX20_STATE) = R32(RADIO + 0x550); CHENCLR = 1u << 20; radio_off();
    clr(RADIO + 0x110); CHENSET = 1u << 21 | 1u << 22; timer0_shot(); us(200); W(FIX21_STATE) = R32(RADIO + 0x550);
    us(300); W(FIX22_STATE) = R32(RADIO + 0x550); W(FIX22_EVENT) = ev(RADIO + 0x110); CHENCLR = 0xFFFFFFFF; radio_off();

    clr(CLOCK + 0x104); R32(CLOCK + 0x518) = 0; GO(CLOCK + 0x008); WAIT(ev(CLOCK + 0x104));       /* LFCLK from the RC */
    R32(RTC0 + 0x344) = 1u << 16; GO(RTC0); WAIT(R32(RTC0 + 0x504));
    CHENSET = 1u << 28; rtc0_shot(); W(FIX28_STATE) = R32(RADIO + 0x550); CHENCLR = 1u << 28; radio_off();
    CHENSET = 1u << 29; rtc0_shot(); W(FIX29_STATE) = R32(RADIO + 0x550); CHENCLR = 1u << 29; radio_off();

    GO(TIMER0 + 0x004); R32(TIMER0 + 0x200) = 0; R32(TIMER0 + 0x508) = 3; GO(TIMER0 + 0x00C); GO(TIMER0);
    us(2000); GO(TIMER0 + 0x048); SYNC(); W(FIX30_BEFORE) = R32(TIMER0 + 0x548);
    CHENSET = 1u << 30; rtc0_shot(); GO(TIMER0 + 0x048); SYNC(); W(FIX30_TIMER0) = R32(TIMER0 + 0x548);
    CHENCLR = 1u << 30;
    GO(TIMER0 + 0x004); GO(TIMER0 + 0x00C); us(20); GO(TIMER0 + 0x048); SYNC(); W(FIX31_BEFORE) = R32(TIMER0 + 0x548);
    counter_on(); R32(PPI + 0x910 + 4 * 31) = EVCOUNT;
    CHENSET = 1u << 31; rtc0_shot(); GO(TIMER0 + 0x048); SYNC(); W(FIX31_TIMER0) = R32(TIMER0 + 0x548);
    W(FIX31_FORK) = counted();
    done();
    return 0;
}
