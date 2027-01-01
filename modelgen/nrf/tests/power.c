/* POWER of the nRF52840, from the product specification's chapters POWER and GPIO. The program runs three times:
   from power-on, after its own soft reset, and after System OFF, ended by P0.11 going high at 400 ms. GPREGRET says which run it is.
   nrf_test.h clears the result words at each start, so they are kept in `keep`, in RAM that no start-up code touches and that is retained in System OFF. */
#define WORDS(X) X(ON_RESETREAS) X(ON_GPREGRET) X(ON_MAINREG) X(ON_USBREG) X(ON_EVENTS) \
    X(VBUS_EVENTS) X(VBUS_STATUS) X(VBUS_RDY_AFTER) X(VBUS_GONE_EVENTS) X(VBUS_GONE_STATUS) X(INT_BITS) X(HANDLER_BEFORE) X(HANDLER_RUNS) X(EVENTS_CLEAR) \
    X(SLEEP_BEFORE) X(SLEEP_EVENTS) \
    X(SOFT_RUNS) X(SOFT_RESETREAS) X(SOFT_GPREGRET) X(SOFT_GPREGRET2) X(SOFT_RAM) X(SOFT_PERIPHERAL) X(SOFT_GPIO) X(REAS_ZERO_KEEPS) \
    X(OFF_PIN_BEFORE) X(OFF_CPU_WENT_ON) X(WAKE_RUNS) X(WAKE_RESETREAS) X(WAKE_GPREGRET) X(WAKE_GPREGRET2) X(WAKE_RAM) X(WAKE_PERIPHERAL) X(WAKE_GPIO) X(WAKE_PIN) X(REAS_CLEAR_ONE) X(REAS_CLEAR_ALL)
#include "nrf_test.h"
/* ---- helpers, the same text in every file of this set so that each compiles alone ---- */
#define CLK   0x40000000u
#define PPI   0x4001F000u
#define TMR   0x4001A000u   /* TIMER3: free running, 16 MHz, 32 bits; CC[5] is read by the CPU, CC[0..4] are captured over PPI */
#define CNT   0x4001B000u   /* TIMER4: counts one event; compare 0 and 1 mark its n1-th and n2-th */
#define GPIO(p) (0x50000000u + 0x300u * ((p) / 32u))
#define OUTSET(p) R32(GPIO(p) + 0x508u) = 1u << ((p) % 32u)
#define OUTCLR(p) R32(GPIO(p) + 0x50Cu) = 1u << ((p) % 32u)
#define PIN_IN(p) ((R32(GPIO(p) + 0x510u) >> ((p) % 32u)) & 1u)
#define PIN_CNF(p) R32(GPIO(p) + 0x700u + 4u * ((p) % 32u))   /* DIR 0, INPUT 1 (1 = off), PULL 3:2 (1 down, 3 up), DRIVE 10:8 (6 = S0D1), SENSE 17:16 (2 high, 3 low) */
#define CAPTURE(n) (TMR + 0x40u + 4u * (n))
#define CC(n) R32(TMR + 0x540u + 4u * (n))
static inline void hfxo_on(void) { R32(CLK + 0x100u) = 0; R32(CLK) = 1; WAIT(R32(CLK + 0x100u)); }
static inline void clock_on(void)
{
    R32(TMR + 0x004u) = 1; R32(TMR + 0x504u) = 0; R32(TMR + 0x508u) = 3; R32(TMR + 0x510u) = 0; R32(TMR + 0x00Cu) = 1; R32(TMR) = 1;
}
static inline uint32_t now(void) { R32(CAPTURE(5)) = 1; return CC(5); }
static inline void sleep_us(uint32_t us) { uint32_t t = now(); while (now() - t < us * 16u) { } }
static inline uint32_t in_us(uint32_t ticks) { return (ticks + 8u) / 16u; }
static inline void ppi(uint32_t ch, uint32_t event, uint32_t task)
{
    R32(PPI + 0x510u + 8u * ch) = event; R32(PPI + 0x514u + 8u * ch) = task; R32(PPI + 0x504u) = 1u << ch;
}
static inline void ppi_off(uint32_t ch) { R32(PPI + 0x508u) = 1u << ch; }
/* Count `event` from now on; CC[3] and CC[4] get the time of its n1-th and n2-th occurrence. PPI channels 14 to 16. */
static inline void count_from_here(uint32_t event, uint32_t n1, uint32_t n2)
{
    ppi_off(14);
    R32(CNT + 0x004u) = 1; R32(CNT + 0x504u) = 1; R32(CNT + 0x508u) = 3; R32(CNT + 0x00Cu) = 1;
    R32(CNT + 0x540u) = n1; R32(CNT + 0x544u) = n2; R32(CNT + 0x140u) = 0; R32(CNT + 0x144u) = 0; R32(CNT) = 1;
    ppi(15, CNT + 0x140u, CAPTURE(3)); ppi(16, CNT + 0x144u, CAPTURE(4)); ppi(14, event, CNT + 0x008u);
}
static inline uint32_t counted(void) { R32(CNT + 0x054u) = 1; return R32(CNT + 0x554u); }
static inline uint32_t count_reached_2(void) { return R32(CNT + 0x144u); }
static inline uint32_t count_gap(void) { return CC(4) - CC(3); }
/* For each bit whose event is set now: INTENSET alone makes the interrupt pending, INTENCLR ends that, and both read the mask. Returns the bits for which all held. */
static inline uint32_t int_bits(uint32_t base, int irq, uint32_t bits)
{
    uint32_t good = 0;
    irq_off(irq); R32(base + 0x308u) = 0xFFFFFFFFu;
    for (uint32_t b = 0; b < 32; b++) {
        uint32_t m = 1u << b, on = 0, off = 0;
        if (!(bits & m)) continue;
        (void)R32(base + 0x304u); irq_unpend(irq);
        R32(base + 0x304u) = m;
        uint32_t ok = R32(base + 0x304u) == m && R32(base + 0x308u) == m;
        for (int i = 0; i < 40; i++) on |= irq_pending(irq);
        R32(base + 0x308u) = m;
        ok = ok && R32(base + 0x304u) == 0;
        irq_unpend(irq);
        for (int i = 0; i < 40; i++) off |= irq_pending(irq);
        if (ok && on && !off) good |= m;
    }
    return good;
}
/* Vectors in RAM: nrf_test.h's weak IRQ<n>_Handler can't be defined a second time in the file that includes it. index 3 is HardFault, 16 + n is interrupt n. */
static inline void set_vector(uint32_t index, void (*handler)(void))
{
    static volatile uint32_t table[64] __attribute__((aligned(256)));
    if (R32(0xE000ED08u) != (uint32_t)(uintptr_t)table) {
        for (uint32_t i = 0; i < 64; i++) table[i] = R32(4u * i);
        __asm volatile("dsb"); R32(0xE000ED08u) = (uint32_t)(uintptr_t)table; __asm volatile("dsb\n isb");
    }
    table[index] = (uint32_t)(uintptr_t)handler; __asm volatile("dsb");
}
/* ---- end of helpers ---- */
#define POWER 0x40000000u
#define SLEEPENTER  R32(POWER + 0x114u)
#define SLEEPEXIT   R32(POWER + 0x118u)
#define USBDETECTED R32(POWER + 0x11Cu)
#define USBREMOVED  R32(POWER + 0x120u)
#define USBPWRRDY   R32(POWER + 0x124u)
#define RESETREAS   R32(POWER + 0x400u)
#define USBREGSTATUS R32(POWER + 0x438u)
#define SYSTEMOFF   R32(POWER + 0x500u)
#define GPREGRET    R32(POWER + 0x51Cu)
#define GPREGRET2   R32(POWER + 0x520u)
#define MAINREGSTATUS R32(POWER + 0x640u)
#define RAM_POWERSET(n) R32(POWER + 0x904u + 16u * (n))
#define PWM_COUNTERTOP R32(0x4001C508u)
enum { AFTER_SOFT = 0xA1, AFTER_OFF = 0xA2 };

static volatile uint32_t keep[W_COUNT], pattern[4], handler_runs;
static void on_irq(void) { handler_runs++; R32(POWER + 0x308u) = 0xFFFFFFFFu; USBPWRRDY = 0; (void)USBPWRRDY; }
static void on_timer(void) { R32(TMR + 0x308u) = 0xFFFFFFFFu; R32(TMR + 0x140u) = 0; (void)R32(TMR + 0x140u); }

static void save(void) { for (uint32_t i = 1; i < W_COUNT; i++) keep[i] = RESULTS[i]; __asm volatile("dsb"); }
static void restore(void) { for (uint32_t i = 1; i < W_COUNT; i++) RESULTS[i] = keep[i]; }
static uint32_t pattern_ok(void) { return pattern[0] == 0x12345678u && pattern[1] == 0x9ABCDEF0u && pattern[2] == 0x0F1E2D3Cu && pattern[3] == 0x4B5A6978u; }

static void from_power_on(void)
{
    W(ON_RESETREAS) = RESETREAS; W(ON_GPREGRET) = GPREGRET | GPREGRET2 << 8; W(ON_MAINREG) = MAINREGSTATUS; W(ON_USBREG) = USBREGSTATUS;
    W(ON_EVENTS) = USBDETECTED | USBREMOVED << 1 | USBPWRRDY << 2;
    RESETREAS = 0xFFFFFFFFu;
    handler_runs = 0;
    hfxo_on(); clock_on();

    /* ---- VBUS comes at 50 ms and goes at 100 ms ---- */
    ppi(0, POWER + 0x11Cu, CAPTURE(0)); ppi(1, POWER + 0x124u, CAPTURE(1));
    WAIT(USBDETECTED); WAIT(USBPWRRDY); W(VBUS_EVENTS) = USBDETECTED | USBREMOVED << 1 | USBPWRRDY << 2; W(VBUS_STATUS) = USBREGSTATUS; W(VBUS_RDY_AFTER) = (int32_t)(CC(1) - CC(0)) >= 0;
    R32(PPI + 0x508u) = 3;
    WAIT(USBREMOVED); W(VBUS_GONE_EVENTS) = USBREMOVED; W(VBUS_GONE_STATUS) = USBREGSTATUS;
    /* INTENSET and INTENCLR are shared with CLOCK at the same address; none of its events is enabled here. */
    W(INT_BITS) = int_bits(POWER, 0, 1u << 7 | 1u << 8 | 1u << 9);
    set_vector(16, on_irq); irq_unpend(0); irqs_allowed(); irq_on(0); sleep_us(5); W(HANDLER_BEFORE) = handler_runs;
    R32(POWER + 0x304u) = 1u << 9; sleep_us(5); W(HANDLER_RUNS) = handler_runs; irq_off(0);
    USBDETECTED = 0; USBREMOVED = 0; USBPWRRDY = 0; W(EVENTS_CLEAR) = USBDETECTED | USBREMOVED | USBPWRRDY;

    /* ---- sleep, ended by a timer interrupt ---- */
    SLEEPENTER = 0; SLEEPEXIT = 0; W(SLEEP_BEFORE) = SLEEPENTER | SLEEPEXIT;
    set_vector(16 + 26, on_timer); R32(TMR + 0x140u) = 0; CC(0) = now() + 16000u; R32(TMR + 0x304u) = 1u << 16; irq_unpend(26); irq_on(26);
    __asm volatile("dsb\n wfi\n isb");
    sleep_us(10); irq_off(26); W(SLEEP_EVENTS) = SLEEPENTER | SLEEPEXIT << 1;

    /* ---- soft reset ---- */
    pattern[0] = 0x12345678u; pattern[1] = 0x9ABCDEF0u; pattern[2] = 0x0F1E2D3Cu; pattern[3] = 0x4B5A6978u;
    PWM_COUNTERTOP = 777; OUTSET(13); PIN_CNF(13) = 1;
    GPREGRET2 = 0x3C; GPREGRET = AFTER_SOFT; save();
    __asm volatile("cpsid i\n dsb");
    R32(0xE000ED0Cu) = 0x05FA0004u;
    __asm volatile("dsb");
    sleep_us(10000);                    /* still here: no reset happened, the rest stays 0 */
}

static void after_soft_reset(void)
{
    restore();
    W(SOFT_RUNS) = 1; W(SOFT_RESETREAS) = RESETREAS; W(SOFT_GPREGRET) = GPREGRET; W(SOFT_GPREGRET2) = GPREGRET2; W(SOFT_RAM) = pattern_ok();
    W(SOFT_PERIPHERAL) = PWM_COUNTERTOP; W(SOFT_GPIO) = (R32(GPIO(13) + 0x514u) >> 13 & 1u) | (R32(GPIO(13) + 0x504u) >> 13 & 1u) << 1;
    RESETREAS = 0; W(REAS_ZERO_KEEPS) = RESETREAS;

    /* ---- System OFF: P0.11 is low until 400 ms and wakes the chip when high; VBUS is absent, it would wake it too ---- */
    hfxo_on(); clock_on();
    PWM_COUNTERTOP = 777; OUTSET(13); PIN_CNF(13) = 1;
    PIN_CNF(11) = 1u << 2; sleep_us(100); W(OFF_PIN_BEFORE) = PIN_IN(11); PIN_CNF(11) = 1u << 2 | 2u << 16; sleep_us(100);
    RAM_POWERSET(0) = 0x30003u; RAM_POWERSET(1) = 0x30003u;
    GPREGRET2 = 0xC3; GPREGRET = AFTER_OFF; W(OFF_CPU_WENT_ON) = 0; save();
    R32(CLK + 0x004u) = 1;
    __asm volatile("cpsid i\n dsb");
    SYSTEMOFF = 1;
    __asm volatile("dsb");
    sleep_us(20000);                    /* only reached if the chip stays on */
    keep[W_OFF_CPU_WENT_ON] = 1; W(OFF_CPU_WENT_ON) = 1;
    for (uint32_t i = 0; i < 20; i++) sleep_us(50000);
}

static void after_system_off(void)
{
    restore();
    W(WAKE_RUNS) = 1; W(WAKE_RESETREAS) = RESETREAS; W(WAKE_GPREGRET) = GPREGRET; W(WAKE_GPREGRET2) = GPREGRET2; W(WAKE_RAM) = pattern_ok();
    W(WAKE_PERIPHERAL) = PWM_COUNTERTOP; W(WAKE_GPIO) = (R32(GPIO(13) + 0x514u) >> 13 & 1u) | (R32(GPIO(13) + 0x504u) >> 13 & 1u) << 1;
    PIN_CNF(11) = 1u << 2; clock_on(); sleep_us(10); W(WAKE_PIN) = PIN_IN(11);
    RESETREAS = 1u << 16; W(REAS_CLEAR_ONE) = RESETREAS; RESETREAS = 1u << 2; W(REAS_CLEAR_ALL) = RESETREAS;
}

int main(void)
{
    uint32_t run = GPREGRET;
    if (run == AFTER_SOFT) after_soft_reset();
    else if (run == AFTER_OFF) after_system_off();
    else from_power_on();
    GPREGRET = 0; GPREGRET2 = 0;
    done();
    return 0;
}
