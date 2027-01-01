/* SAADC of the nRF52840, from the product specification's chapter SAADC.
   Volts at the pins (see `inputs`): AIN0 P0.02 0.50, AIN1 P0.03 1.00, AIN2 P0.04 0.25, AIN3 P0.05 0.90, AIN4 P0.28 1.80, AIN5 P0.29 0.10, AIN6 P0.30 1.50; VDD = VDDH = 3.0 V.
   The scan comes after every single-channel test: going back from scan to one channel is erratum 212. */
#define WORDS(X) X(RESET_CONFIG) X(RESET_LIMIT) X(RESET_RESOLUTION) X(RESET_STATE) \
    X(CAL_DONE) X(CAL_OTHER_EVENTS) \
    X(ONE_EVENTS) X(ONE_AMOUNT) X(ONE_VALUE) X(ONE_GUARD) X(EVENTS_CLEAR) \
    X(G1_6) X(G1_6_HALF) X(G1_5) X(G1_4) X(G1_3) X(G1_2) X(G1) X(G2) X(G4) X(G1_4_VDD) X(G1_VDD) \
    X(R8) X(R12) X(R14) X(OVER_RANGE) X(VDD_IN) X(VDDHDIV5_IN) \
    X(DIFF_POS) X(DIFF_NEG_ABS) X(DIFF_NEG_SIGN) X(DIFF_12) X(SE_IGNORES_PSELN) \
    X(T3_TICKS) X(T10_TICKS) X(T40_TICKS) X(BUSY) X(BUSY_AFTER) \
    X(LIM_ABOVE) X(LIM_INSIDE) X(LIM_BELOW) X(LIM_OTHER_CHANNEL) \
    X(OS_AFTER_3) X(OS_AFTER_4) X(OS_DONES) X(OS_VALUE) X(BURST_RESULTS) X(BURST_DONES) X(BURST_VALUE) X(BURST_TICKS) \
    X(DB_FIRST) X(DB_SECOND) X(DB_FIRST_KEPT) \
    X(PPI_GOOD) X(PPI_END_GAP_US) X(PPI_ENDS) X(PPI_AMOUNT) X(PPI_SPARE_KEPT) \
    X(RATE_GAP_US) X(RATE_AMOUNT) X(RATE_AFTER_STOP) \
    X(STOP_EVENT) X(STOP_AMOUNT) X(STOP_END) X(STOP_IDLE) \
    X(INT_BITS) X(HANDLER_BEFORE) X(HANDLER_RUNS) \
    X(SCAN_END_AFTER_1) X(SCAN_RESULTS_AFTER_1) X(SCAN_TICKS) X(SCAN_END_AFTER_2) X(SCAN_AMOUNT) X(SCAN_0) X(SCAN_1) X(SCAN_2) X(SCAN_3) X(SCAN_4) X(SCAN_5) X(SCAN_GUARD)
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
#define ADC 0x40007000u
#define T_START  R32(ADC + 0x000u)
#define T_SAMPLE R32(ADC + 0x004u)
#define T_STOP   R32(ADC + 0x008u)
#define T_CAL    R32(ADC + 0x00Cu)
#define STARTED  R32(ADC + 0x100u)
#define END      R32(ADC + 0x104u)
#define DONE_EV  R32(ADC + 0x108u)
#define RESULTDONE R32(ADC + 0x10Cu)
#define CALDONE  R32(ADC + 0x110u)
#define STOPPED  R32(ADC + 0x114u)
#define LIMITH(c) R32(ADC + 0x118u + 8u * (c))
#define LIMITL(c) R32(ADC + 0x11Cu + 8u * (c))
#define STATUS   R32(ADC + 0x400u)
#define ENABLE   R32(ADC + 0x500u)
#define PSELP(c) R32(ADC + 0x510u + 16u * (c))
#define PSELN(c) R32(ADC + 0x514u + 16u * (c))
#define CONFIG(c) R32(ADC + 0x518u + 16u * (c))
#define LIMIT(c) R32(ADC + 0x51Cu + 16u * (c))
#define RESOLUTION R32(ADC + 0x5F0u)
#define OVERSAMPLE R32(ADC + 0x5F4u)
#define SAMPLERATE R32(ADC + 0x5F8u)
#define PTR      R32(ADC + 0x62Cu)
#define MAXCNT   R32(ADC + 0x630u)
#define AMOUNT   R32(ADC + 0x634u)
#define AIN(n) ((n) + 1u)
#define VDD 9u
#define VDDHDIV5 13u
enum { X1_6, X1_5, X1_4, X1_3, X1_2, X1, X2, X4 };
enum { A3, A5, A10, A15, A20, A40 };
#define CFG(gain, tacq) ((uint32_t)(gain) << 8 | (uint32_t)(tacq) << 16)
#define REF_VDD  (1u << 12)
#define DIFF     (1u << 20)
#define BURST    (1u << 24)
#define TIM2 0x4000A000u
#define SAMPLE_TASK (ADC + 0x004u)
#define END_EVENT   (ADC + 0x104u)
#define DONE_EVENT  (ADC + 0x108u)
#define RESULT_EVENT (ADC + 0x10Cu)

static volatile int16_t buf[16], b0[4], b1[4], b2[4], spare[4];
static volatile uint32_t handler_runs;
static void on_irq(void) { handler_runs++; R32(ADC + 0x308u) = 0xFFFFFFFFu; END = 0; (void)END; }

static void clear_events(void)
{
    for (uint32_t o = 0x100; o <= 0x154; o += 4) R32(ADC + o) = 0;
    (void)END;
}
static void begin(volatile int16_t *to, uint32_t n)
{
    PTR = (uint32_t)(uintptr_t)to; MAXCNT = n; STARTED = 0; END = 0; T_START = 1; WAIT(STARTED);
}
static void sample(void) { DONE_EV = 0; T_SAMPLE = 1; WAIT(DONE_EV); }
static void stop(void) { STOPPED = 0; T_STOP = 1; WAIT(STOPPED); }
static void channel(uint32_t c, uint32_t p, uint32_t n, uint32_t config) { PSELP(c) = p; PSELN(c) = n; CONFIG(c) = config; }
/* One conversion on channel 0. */
static int32_t conv(uint32_t p, uint32_t n, uint32_t config, uint32_t resolution)
{
    channel(0, p, n, config); RESOLUTION = resolution;
    buf[0] = 0x7A7A; buf[1] = 0x7A7A;
    begin(buf, 1); T_SAMPLE = 1; WAIT(END); stop();
    return buf[0];
}
/* Ticks from the SAMPLE task (sent by a timer compare) to END; `busy` is STATUS 2 us after it. */
static uint32_t conv_time(uint32_t n, volatile uint32_t *busy)
{
    begin(buf, n);
    ppi(0, TMR + 0x148u, SAMPLE_TASK); ppi(1, END_EVENT, CAPTURE(0));
    CC(2) = now() + 320u;
    uint32_t at = CC(2);
    while ((int32_t)(now() - at) < 32) { }
    *busy = STATUS;
    WAIT(END);
    ppi_off(0); ppi_off(1);
    stop();
    return CC(0) - at;
}

int main(void)
{
    volatile uint32_t busy;
    W(RESET_CONFIG) = CONFIG(3); W(RESET_LIMIT) = LIMIT(3); W(RESET_RESOLUTION) = RESOLUTION;
    W(RESET_STATE) = ENABLE | PSELP(0) | PSELP(7) | PSELN(0) | OVERSAMPLE | SAMPLERATE | MAXCNT | AMOUNT | STATUS | R32(ADC + 0x300u);
    handler_runs = 0;
    hfxo_on(); clock_on();
    ENABLE = 1; clear_events();

    /* ---- calibration, before START (erratum 237) ---- */
    channel(0, AIN(0), 0, CFG(X1_6, A10));
    T_CAL = 1; WAIT(CALDONE); W(CAL_DONE) = CALDONE; sleep_us(100);
    W(CAL_OTHER_EVENTS) = DONE_EV | RESULTDONE << 1 | END << 2 | STARTED << 3 | STOPPED << 4;
    clear_events();

    /* ---- one conversion ---- */
    buf[0] = buf[1] = 0x7A7A; RESOLUTION = 1;
    begin(buf, 1); T_SAMPLE = 1; WAIT(END);
    W(ONE_EVENTS) = STARTED | END << 1 | DONE_EV << 2 | RESULTDONE << 3 | CALDONE << 4 | STOPPED << 5;
    W(ONE_AMOUNT) = AMOUNT; W(ONE_VALUE) = (uint32_t)(int32_t)buf[0]; W(ONE_GUARD) = (uint32_t)(int32_t)buf[1];
    stop(); clear_events();
    W(EVENTS_CLEAR) = STARTED | END | DONE_EV | RESULTDONE | CALDONE | STOPPED;

    /* ---- gain, reference, resolution ---- */
    W(G1_6) = (uint32_t)conv(AIN(0), 0, CFG(X1_6, A10), 1);
    W(G1_6_HALF) = (uint32_t)conv(AIN(4), 0, CFG(X1_6, A10), 1);
    W(G1_5) = (uint32_t)conv(AIN(1), 0, CFG(X1_5, A10), 1);
    W(G1_4) = (uint32_t)conv(AIN(1), 0, CFG(X1_4, A10), 1);
    W(G1_3) = (uint32_t)conv(AIN(1), 0, CFG(X1_3, A10), 1);
    W(G1_2) = (uint32_t)conv(AIN(3), 0, CFG(X1_2, A10), 1);
    W(G1) = (uint32_t)conv(AIN(0), 0, CFG(X1, A10), 1);
    W(G2) = (uint32_t)conv(AIN(2), 0, CFG(X2, A10), 1);
    W(G4) = (uint32_t)conv(AIN(5), 0, CFG(X4, A10), 1);
    W(G1_4_VDD) = (uint32_t)conv(AIN(1), 0, CFG(X1_4, A10) | REF_VDD, 1);
    W(G1_VDD) = (uint32_t)conv(AIN(0), 0, CFG(X1, A10) | REF_VDD, 1);
    W(R8) = (uint32_t)conv(AIN(0), 0, CFG(X1, A10), 0);
    W(R12) = (uint32_t)conv(AIN(0), 0, CFG(X1, A10), 2);
    W(R14) = (uint32_t)conv(AIN(0), 0, CFG(X1, A10), 3);
    W(OVER_RANGE) = (uint32_t)conv(AIN(6), 0, CFG(X1, A10), 1);
    W(VDD_IN) = (uint32_t)conv(VDD, 0, CFG(X1_6, A10), 1);
    W(VDDHDIV5_IN) = (uint32_t)conv(VDDHDIV5, 0, CFG(X1_2, A40), 1);
    W(SE_IGNORES_PSELN) = (uint32_t)conv(AIN(0), AIN(2), CFG(X1, A10), 1);
    W(DIFF_POS) = (uint32_t)conv(AIN(0), AIN(2), CFG(X1, A10) | DIFF, 1);
    W(DIFF_12) = (uint32_t)conv(AIN(0), AIN(2), CFG(X1, A10) | DIFF, 2);
    W(DIFF_NEG_ABS) = (uint32_t)-conv(AIN(2), AIN(0), CFG(X1, A10) | DIFF, 1);
    W(DIFF_NEG_SIGN) = ((uint32_t)(uint16_t)buf[0]) >> 9;      /* sign extended: bits 15 to 9 all set */

    /* ---- time: acquisition plus less than 2 us ---- */
    RESOLUTION = 1;
    channel(0, AIN(0), 0, CFG(X1, A3)); W(T3_TICKS) = conv_time(1, &busy);
    channel(0, AIN(0), 0, CFG(X1, A10)); W(T10_TICKS) = conv_time(1, &busy);
    channel(0, AIN(0), 0, CFG(X1, A40)); W(T40_TICKS) = conv_time(1, &busy); W(BUSY) = busy; W(BUSY_AFTER) = STATUS;

    /* ---- limits; 853 is what the channel reads ---- */
    clear_events(); LIMIT(0) = 600u << 16 | 400u; conv(AIN(0), 0, CFG(X1, A10), 1); W(LIM_ABOVE) = LIMITH(0) | LIMITL(0) << 1;
    clear_events(); LIMIT(0) = 950u << 16 | 750u; conv(AIN(0), 0, CFG(X1, A10), 1); W(LIM_INSIDE) = LIMITH(0) | LIMITL(0) << 1;
    clear_events(); LIMIT(0) = 1000u << 16 | 950u; conv(AIN(0), 0, CFG(X1, A10), 1); W(LIM_BELOW) = LIMITH(0) | LIMITL(0) << 1;
    W(LIM_OTHER_CHANNEL) = LIMITH(1) | LIMITL(1) | LIMITH(7) | LIMITL(7);

    /* ---- interrupts, while LIMITL is still set and LIMITH is added ---- */
    LIMIT(0) = 600u << 16 | 400u; conv(AIN(0), 0, CFG(X1, A10), 1); T_CAL = 1; WAIT(CALDONE);
    W(INT_BITS) = int_bits(ADC, 7, 0xFF);
    set_vector(16 + 7, on_irq); irq_unpend(7); irqs_allowed(); irq_on(7); sleep_us(5); W(HANDLER_BEFORE) = handler_runs;
    R32(ADC + 0x304u) = 1u << 1; sleep_us(5); W(HANDLER_RUNS) = handler_runs; irq_off(7);
    LIMIT(0) = 0x7FFF8000u;

    /* ---- oversampling 4 times: by hand, then as a burst ---- */
    channel(0, AIN(0), 0, CFG(X1, A10)); OVERSAMPLE = 2; RESOLUTION = 2; clear_events();
    begin(buf, 1); count_from_here(DONE_EVENT, 1, 4);
    sample(); sample(); sample(); sleep_us(20); W(OS_AFTER_3) = RESULTDONE | END << 1;
    sample(); WAIT(END); W(OS_AFTER_4) = RESULTDONE | END << 1; W(OS_DONES) = counted(); W(OS_VALUE) = (uint32_t)(int32_t)buf[0]; stop();
    CONFIG(0) |= BURST; clear_events();
    count_from_here(DONE_EVENT, 1, 4);
    W(BURST_TICKS) = conv_time(1, &busy); W(BURST_DONES) = counted(); W(BURST_RESULTS) = RESULTDONE | END << 1 | AMOUNT << 4; W(BURST_VALUE) = (uint32_t)(int32_t)buf[0];
    CONFIG(0) &= ~BURST; OVERSAMPLE = 0; RESOLUTION = 1;

    /* ---- RESULT.PTR may be written for the next buffer once STARTED has come ---- */
    b0[0] = b1[0] = 0x7A7A;
    channel(0, AIN(0), 0, CFG(X1, A10));
    begin(b0, 1); PTR = (uint32_t)(uintptr_t)b1; T_SAMPLE = 1; WAIT(END); W(DB_FIRST) = (uint32_t)(int32_t)b0[0]; W(DB_FIRST_KEPT) = (uint32_t)(int32_t)b1[0];
    STARTED = 0; END = 0; T_START = 1; WAIT(STARTED); T_SAMPLE = 1; WAIT(END); W(DB_SECOND) = (uint32_t)(int32_t)b1[0]; stop();

    /* ---- three buffers of four without a gap: TIMER2 samples every 50 us, END starts the next buffer ---- */
    for (int i = 0; i < 4; i++) b0[i] = b1[i] = b2[i] = spare[i] = 0x7A7A;
    clear_events();
    R32(TIM2 + 0x004u) = 1; R32(TIM2 + 0x504u) = 0; R32(TIM2 + 0x508u) = 3; R32(TIM2 + 0x510u) = 4; R32(TIM2 + 0x00Cu) = 1;
    R32(TIM2 + 0x540u) = 50; R32(TIM2 + 0x200u) = 1;            /* COMPARE0 clears */
    begin(b0, 4); PTR = (uint32_t)(uintptr_t)b1; STARTED = 0;
    count_from_here(END_EVENT, 1, 3);
    ppi(2, END_EVENT, ADC); ppi(0, TIM2 + 0x140u, SAMPLE_TASK);
    R32(TIM2) = 1;
    WAIT(STARTED); STARTED = 0; PTR = (uint32_t)(uintptr_t)b2;
    WAIT(STARTED); STARTED = 0; PTR = (uint32_t)(uintptr_t)spare;
    ppi_off(2);
    WAIT(count_reached_2());
    R32(TIM2 + 0x004u) = 1; ppi_off(0);
    W(PPI_AMOUNT) = AMOUNT; W(PPI_ENDS) = counted(); W(PPI_END_GAP_US) = in_us(count_gap());
    { uint32_t good = 0; for (int i = 0; i < 4; i++) good += (b0[i] > 810 && b0[i] < 900) + (b1[i] > 810 && b1[i] < 900) + (b2[i] > 810 && b2[i] < 900); W(PPI_GOOD) = good; }
    W(PPI_SPARE_KEPT) = (uint32_t)(int32_t)spare[0];
    stop();

    /* ---- the SAADC's own timer: 16 MHz / 1600, one SAMPLE starts it, STOP ends it ---- */
    clear_events(); SAMPLERATE = 1u << 12 | 1600u;
    begin(buf, 8); count_from_here(RESULT_EVENT, 2, 7); T_SAMPLE = 1; WAIT(END);
    W(RATE_AMOUNT) = AMOUNT; W(RATE_GAP_US) = in_us(count_gap()); stop();
    { uint32_t n = counted(); sleep_us(1000); W(RATE_AFTER_STOP) = counted() - n; }
    SAMPLERATE = 0;

    /* ---- STOP part of the way, and with nothing started ---- */
    clear_events(); begin(buf, 8); sample(); sample(); sample(); sleep_us(20);
    stop(); W(STOP_EVENT) = STOPPED; W(STOP_AMOUNT) = AMOUNT; W(STOP_END) = END;
    STOPPED = 0; T_STOP = 1; WAIT(STOPPED); W(STOP_IDLE) = STOPPED;

    /* ---- scan: channels 0, 1 and 5, in the order of the channels, not of the pins ---- */
    for (int i = 0; i < 16; i++) buf[i] = 0x7A7A;
    RESOLUTION = 2; clear_events();
    channel(0, AIN(3), 0, CFG(X1_6, A10)); channel(1, AIN(0), 0, CFG(X1_6, A10)); channel(5, AIN(1), 0, CFG(X1_6, A10));
    begin(buf, 6); count_from_here(RESULT_EVENT, 3, 100);
    CC(2) = now() + 320u; ppi(0, TMR + 0x148u, SAMPLE_TASK);
    sleep_us(120); ppi_off(0);
    W(SCAN_TICKS) = CC(3) - CC(2); W(SCAN_END_AFTER_1) = END; W(SCAN_RESULTS_AFTER_1) = counted();
    T_SAMPLE = 1; WAIT(END); W(SCAN_END_AFTER_2) = END; W(SCAN_AMOUNT) = AMOUNT;
    W(SCAN_0) = (uint32_t)(int32_t)buf[0]; W(SCAN_1) = (uint32_t)(int32_t)buf[1]; W(SCAN_2) = (uint32_t)(int32_t)buf[2];
    W(SCAN_3) = (uint32_t)(int32_t)buf[3]; W(SCAN_4) = (uint32_t)(int32_t)buf[4]; W(SCAN_5) = (uint32_t)(int32_t)buf[5];
    W(SCAN_GUARD) = (uint32_t)(int32_t)buf[6];
    stop(); ENABLE = 0;
    done();
    return 0;
}
