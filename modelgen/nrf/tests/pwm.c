/* PWM0 of the nRF52840, from the product specification's chapter PWM. Outputs P0.13 to P0.16, input buffers connected.
   Edges are timed by the chip itself: SENSE on the output pin, GPIOTE's PORT event, PPI, TIMER3. (A GPIOTE IN channel would turn the pin into an input, PS GPIOTE.)
   Most runs use a period of 1000 us: PRESCALER DIV_16, COUNTERTOP 1000, so a compare value is a time in us.
   After done() the last waveform keeps running for the runner's `pins`. */
#define WORDS(X) X(RESET_TOP) X(RESET_STATE) X(RESET_PSEL) \
    X(PERIOD_1MS) X(PERIOD_DIV16) X(PRESCALERS) X(PERIOD_UPDOWN) X(TOP_LIVE) \
    X(FALLING_HIGH_US) X(FALLING_FALL_AT) X(RISING_HIGH_US) X(RISING_RISE_AT) X(UD_HIGH_US) X(UD_FALL_AT) X(UD_RISE_AT) X(UD_RISING_HIGH_US) \
    X(ZERO_LOW) X(TOP_HIGH) X(OVER_TOP_HIGH) X(RISING_ZERO_HIGH) \
    X(COMMON_0) X(COMMON_1) X(COMMON_2) X(COMMON_3) X(GROUP_0) X(GROUP_1) X(GROUP_2) X(GROUP_3) \
    X(SINGLE_0) X(SINGLE_1) X(SINGLE_2) X(SINGLE_3) X(WAVE_0) X(WAVE_1) X(WAVE_2) X(WAVE_PERIOD_US) X(WAVE_SWEEP_US) \
    X(SEQEND_US) X(SEQEND_REFRESH1_US) X(EDGES_REFRESH0) X(EDGES_REFRESH1) X(HOLD_EDGES) X(ONCE_EVENTS) \
    X(CHAIN_SEQ1_US) X(CHAIN_LOOPSDONE_US) X(LOOP3_COUNTS) X(LOOP3_GOES_ON) X(LOOP_FROM_SEQ1) \
    X(NO_SHORT_STOPPED) X(SHORT_STOPPED) X(SHORT_SEQEND0_PERIODS) X(SHORT_LOOP_SEQ0) X(SHORT_LOOP_SEQ1) \
    X(STOP_US) X(STOP_PERIODS_AFTER) X(STOP_PIN_LOW) X(STOP_PIN_HIGH) X(RESTARTED) X(STOP_IDLE) \
    X(NEXT_BEFORE) X(NEXT_STAYS) X(NEXT_AFTER) X(NEXT_NOT_RUNNING) \
    X(EVENTS_CLEAR) X(INT_BITS) X(HANDLER_BEFORE) X(HANDLER_RUNS)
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
#define PWM 0x4001C000u
#define T_STOP      R32(PWM + 0x004u)
#define T_SEQSTART(n) R32(PWM + 0x008u + 4u * (n))
#define T_NEXTSTEP  R32(PWM + 0x010u)
#define EV_STOPPED  (PWM + 0x104u)
#define EV_SEQSTARTED(n) (PWM + 0x108u + 4u * (n))
#define EV_SEQEND(n) (PWM + 0x110u + 4u * (n))
#define EV_PERIODEND (PWM + 0x118u)
#define EV_LOOPSDONE (PWM + 0x11Cu)
#define SHORTS      R32(PWM + 0x200u)
#define ENABLE      R32(PWM + 0x500u)
#define MODE        R32(PWM + 0x504u)
#define COUNTERTOP  R32(PWM + 0x508u)
#define PRESCALER   R32(PWM + 0x50Cu)
#define DECODER     R32(PWM + 0x510u)
#define LOOP        R32(PWM + 0x514u)
#define SEQ_PTR(n)  R32(PWM + 0x520u + 32u * (n))
#define SEQ_CNT(n)  R32(PWM + 0x524u + 32u * (n))
#define SEQ_REFRESH(n) R32(PWM + 0x528u + 32u * (n))
#define SEQ_ENDDELAY(n) R32(PWM + 0x52Cu + 32u * (n))
#define PSEL(n)     R32(PWM + 0x560u + 4u * (n))
#define PORT_EVENT  0x4000617Cu
#define PIN(n) (13u + (n))
#define F 0x8000u            /* FallingEdge: starts high, falls at the compare value */
enum { COMMON, GROUPED, INDIVIDUAL, WAVEFORM };
#define NEXT (1u << 8)
#define MS 16000u            /* ticks */

static volatile uint16_t s0[16], s1[16];
static volatile uint32_t handler_runs;
static void on_irq(void) { handler_runs++; R32(PWM + 0x308u) = 0xFFFFFFFFu; R32(EV_PERIODEND) = 0; (void)R32(EV_PERIODEND); }

static void clear_events(void) { for (uint32_t o = 0x104; o <= 0x11C; o += 4) R32(PWM + o) = 0; (void)R32(EV_STOPPED); }
static void stop(void) { R32(EV_STOPPED) = 0; T_STOP = 1; WAIT(R32(EV_STOPPED)); }
/* Stopped module: one sequence or two, then all else at its plainest. */
static void setup(uint32_t decoder, uint32_t n0, uint32_t n1, uint32_t loop)
{
    SHORTS = 0; MODE = 0; PRESCALER = 4; COUNTERTOP = 1000; DECODER = decoder; LOOP = loop;
    SEQ_PTR(0) = (uint32_t)(uintptr_t)s0; SEQ_CNT(0) = n0; SEQ_REFRESH(0) = 0; SEQ_ENDDELAY(0) = 0;
    SEQ_PTR(1) = (uint32_t)(uintptr_t)s1; SEQ_CNT(1) = n1; SEQ_REFRESH(1) = 0; SEQ_ENDDELAY(1) = 0;
    clear_events();
}
static void start(uint32_t n) { T_SEQSTART(n) = 1; WAIT(R32(EV_SEQSTARTED(n))); }
/* Time of the pin's falling (sense 3) or rising (sense 2) edge after the last period end, within a period of p ticks. */
static uint32_t edge_at(uint32_t pin, uint32_t sense, uint32_t p)
{
    PIN_CNF(pin) = 1u | sense << 16;
    ppi(0, EV_PERIODEND, CAPTURE(1)); ppi(1, PORT_EVENT, CAPTURE(2));
    sleep_us(3u * p / 16u);
    R32(PPI + 0x508u) = 3;
    PIN_CNF(pin) = 1u;
    return (CC(2) + 4u * p - CC(1)) % p;
}
static uint32_t high_us(uint32_t pin, uint32_t p)
{
    uint32_t fall = edge_at(pin, 3, p), rise = edge_at(pin, 2, p);
    return in_us((fall + p - rise) % p);
}
static uint32_t level_sum(void) { uint32_t n = 0; for (int i = 0; i < 50; i++) { n += PIN_IN(PIN(0)); sleep_us(47); } return n; }
static uint32_t five_periods(void) { count_from_here(EV_PERIODEND, 2, 7); WAIT(count_reached_2()); return count_gap(); }
/* How often `event` comes in 20 ms from a start of sequence n. */
static uint32_t in_20ms(uint32_t event, uint32_t n) { clear_events(); count_from_here(event, 1, 2); start(n); sleep_us(20000); uint32_t c = counted(); SHORTS = 0; stop(); return c; }

int main(void)
{
    uint32_t x;
    W(RESET_TOP) = COUNTERTOP; W(RESET_PSEL) = PSEL(0) & PSEL(1) & PSEL(2) & PSEL(3);
    W(RESET_STATE) = ENABLE | MODE | PRESCALER | DECODER | LOOP | SHORTS | R32(PWM + 0x300u) | SEQ_CNT(0) | SEQ_CNT(1) | (SEQ_REFRESH(0) ^ 1u) | SEQ_ENDDELAY(0) | SEQ_ENDDELAY(1);
    handler_runs = 0;
    hfxo_on(); clock_on();
    for (uint32_t i = 0; i < 4; i++) { OUTCLR(PIN(i)); PIN_CNF(PIN(i)) = 1; PSEL(i) = PIN(i); }
    ENABLE = 1;

    /* ---- period ---- */
    s0[0] = 300 | F; setup(COMMON, 1, 1, 0);
    PRESCALER = 0; COUNTERTOP = 16000; start(0); W(PERIOD_1MS) = five_periods(); stop();
    setup(COMMON, 1, 1, 0); start(0); W(PERIOD_DIV16) = five_periods();
    COUNTERTOP = 500; sleep_us(2000); W(TOP_LIVE) = five_periods(); stop();
    x = 0;
    for (uint32_t i = 0; i < 8; i++) {
        setup(COMMON, 1, 1, 0); COUNTERTOP = 200; PRESCALER = i; start(0);
        uint32_t t = five_periods(), want = 1000u << i;
        x |= (uint32_t)(t + 2u >= want && t <= want + 2u) << i;
        stop();
    }
    W(PRESCALERS) = x;
    setup(COMMON, 1, 1, 0); MODE = 1; COUNTERTOP = 500; start(0); W(PERIOD_UPDOWN) = five_periods(); stop();

    /* ---- where the edges are ---- */
    setup(COMMON, 1, 1, 0); start(0); W(FALLING_HIGH_US) = high_us(PIN(0), MS); W(FALLING_FALL_AT) = in_us(edge_at(PIN(0), 3, MS)); stop();
    s0[0] = 300; setup(COMMON, 1, 1, 0); start(0); W(RISING_HIGH_US) = high_us(PIN(0), MS); W(RISING_RISE_AT) = in_us(edge_at(PIN(0), 2, MS)); stop();
    setup(COMMON, 1, 1, 0); MODE = 1; start(0); W(UD_RISING_HIGH_US) = high_us(PIN(0), 2 * MS); stop();
    s0[0] = 300 | F; setup(COMMON, 1, 1, 0); MODE = 1; start(0);
    W(UD_HIGH_US) = high_us(PIN(0), 2 * MS); W(UD_FALL_AT) = in_us(edge_at(PIN(0), 3, 2 * MS)); W(UD_RISE_AT) = in_us(edge_at(PIN(0), 2, 2 * MS)); stop();
    s0[0] = F; setup(COMMON, 1, 1, 0); start(0); sleep_us(1100); W(ZERO_LOW) = level_sum(); stop();
    s0[0] = 1000 | F; setup(COMMON, 1, 1, 0); start(0); sleep_us(1100); W(TOP_HIGH) = level_sum(); stop();
    s0[0] = 1500 | F; setup(COMMON, 1, 1, 0); start(0); sleep_us(1100); W(OVER_TOP_HIGH) = level_sum(); stop();
    s0[0] = 0; setup(COMMON, 1, 1, 0); start(0); sleep_us(1100); W(RISING_ZERO_HIGH) = level_sum(); stop();

    /* ---- which value goes to which output ---- */
    s0[0] = 100 | F; s0[1] = 300 | F; s0[2] = 500 | F; s0[3] = 700 | F;
    setup(COMMON, 1, 1, 0); start(0);
    W(COMMON_0) = high_us(PIN(0), MS); W(COMMON_1) = high_us(PIN(1), MS); W(COMMON_2) = high_us(PIN(2), MS); W(COMMON_3) = high_us(PIN(3), MS); stop();
    setup(GROUPED, 2, 2, 0); start(0);
    W(GROUP_0) = high_us(PIN(0), MS); W(GROUP_1) = high_us(PIN(1), MS); W(GROUP_2) = high_us(PIN(2), MS); W(GROUP_3) = high_us(PIN(3), MS); stop();
    setup(INDIVIDUAL, 4, 4, 0); start(0);
    W(SINGLE_0) = high_us(PIN(0), MS); W(SINGLE_1) = high_us(PIN(1), MS); W(SINGLE_2) = high_us(PIN(2), MS); W(SINGLE_3) = high_us(PIN(3), MS); stop();
    s0[3] = 800; setup(WAVEFORM, 4, 4, 0); start(0);
    W(WAVE_0) = high_us(PIN(0), 12800); W(WAVE_1) = high_us(PIN(1), 12800); W(WAVE_2) = high_us(PIN(2), 12800); W(WAVE_PERIOD_US) = in_us(five_periods()) / 5u; stop();
    for (int i = 0; i < 12; i++) s0[i] = 100 | F;
    s0[3] = 500; s0[7] = 1000; s0[11] = 2000;
    setup(WAVEFORM, 12, 4, 0); count_from_here(EV_PERIODEND, 1, 3); start(0); WAIT(count_reached_2()); W(WAVE_SWEEP_US) = in_us(count_gap()); stop();

    /* ---- one sequence, once ---- */
    s0[0] = 300 | F; s0[1] = F; s0[2] = 300 | F; s0[3] = 300 | F; s0[4] = F;
    for (uint32_t r = 0; r < 2; r++) {
        setup(COMMON, 5, 1, 0); SEQ_REFRESH(0) = r;
        ppi(0, EV_SEQSTARTED(0), CAPTURE(0)); ppi(1, EV_SEQEND(0), CAPTURE(1));
        PIN_CNF(PIN(0)) = 1u | 2u << 16; (void)PIN_IN(PIN(0));
        count_from_here(PORT_EVENT, 1, 2); start(0); sleep_us(15000);
        x = counted(); PIN_CNF(PIN(0)) = 1; ppi_off(0); ppi_off(1);
        if (r) { W(EDGES_REFRESH1) = x; W(SEQEND_REFRESH1_US) = in_us(CC(1) - CC(0)); }
        else { W(EDGES_REFRESH0) = x; W(SEQEND_US) = in_us(CC(1) - CC(0)); W(ONCE_EVENTS) = R32(EV_STOPPED) | R32(EV_SEQSTARTED(0)) << 1 | R32(EV_SEQSTARTED(1)) << 2 | R32(EV_SEQEND(0)) << 3 | R32(EV_SEQEND(1)) << 4 | R32(EV_PERIODEND) << 5 | R32(EV_LOOPSDONE) << 6; }
        stop();
    }
    s0[0] = F; s0[1] = 300 | F; setup(COMMON, 2, 1, 0); start(0); sleep_us(5500);
    PIN_CNF(PIN(0)) = 1u | 2u << 16; (void)PIN_IN(PIN(0)); count_from_here(PORT_EVENT, 1, 2); sleep_us(10000); W(HOLD_EDGES) = counted(); PIN_CNF(PIN(0)) = 1; stop();

    /* ---- two sequences ---- */
    for (int i = 0; i < 4; i++) { s0[i] = 200 | F; s1[i] = 600 | F; }
    setup(COMMON, 4, 2, 1); SEQ_REFRESH(0) = 1; SEQ_ENDDELAY(0) = 1;
    ppi(0, EV_SEQSTARTED(0), CAPTURE(0)); ppi(1, EV_SEQSTARTED(1), CAPTURE(1)); ppi(2, EV_LOOPSDONE, CAPTURE(2));
    start(0); WAIT(R32(EV_LOOPSDONE)); ppi_off(0); ppi_off(1); ppi_off(2);
    W(CHAIN_SEQ1_US) = in_us(CC(1) - CC(0)); W(CHAIN_LOOPSDONE_US) = in_us(CC(2) - CC(1)); stop();
    setup(COMMON, 2, 2, 3);
    x = in_20ms(EV_SEQSTARTED(0), 0); x |= in_20ms(EV_SEQSTARTED(1), 0) << 4; x |= in_20ms(EV_SEQEND(0), 0) << 8; x |= in_20ms(EV_SEQEND(1), 0) << 12; x |= in_20ms(EV_LOOPSDONE, 0) << 16;
    W(LOOP3_COUNTS) = x; W(LOOP3_GOES_ON) = in_20ms(EV_PERIODEND, 0);
    W(LOOP_FROM_SEQ1) = in_20ms(EV_SEQSTARTED(0), 1) | in_20ms(EV_SEQSTARTED(1), 1) << 4;

    /* ---- shortcuts ---- */
    setup(COMMON, 4, 4, 0); start(0); sleep_us(8000); x = R32(EV_STOPPED); stop();
    setup(COMMON, 2, 2, 1); start(0); sleep_us(8000); x |= R32(EV_STOPPED); stop(); W(NO_SHORT_STOPPED) = x;
    setup(COMMON, 4, 4, 0); SHORTS = 1u << 0; count_from_here(EV_PERIODEND, 1, 2); start(0); sleep_us(8000); x = R32(EV_STOPPED); W(SHORT_SEQEND0_PERIODS) = counted(); stop();
    setup(COMMON, 4, 4, 0); SHORTS = 1u << 1; start(1); sleep_us(8000); x |= R32(EV_STOPPED) << 1; stop();
    setup(COMMON, 2, 2, 1); SHORTS = 1u << 4; start(0); sleep_us(8000); x |= R32(EV_STOPPED) << 2; W(SHORT_STOPPED) = x; stop();
    setup(COMMON, 2, 2, 1); SHORTS = 1u << 2; W(SHORT_LOOP_SEQ0) = in_20ms(EV_SEQSTARTED(0), 0);
    setup(COMMON, 2, 2, 1); SHORTS = 1u << 3; W(SHORT_LOOP_SEQ1) = in_20ms(EV_SEQSTARTED(1), 0);

    /* ---- STOP: at the end of the period, and the pin goes back to the GPIO's OUT ---- */
    s0[0] = 1000 | F; setup(COMMON, 1, 1, 0);
    ppi(0, EV_SEQSTARTED(0), CAPTURE(0)); ppi(1, EV_STOPPED, CAPTURE(1)); start(0);
    CC(2) = CC(0) + 2300u * 16u; ppi(2, TMR + 0x148u, PWM + 0x004u);
    WAIT(R32(EV_STOPPED)); R32(PPI + 0x508u) = 7; W(STOP_US) = in_us(CC(1) - CC(0));
    sleep_us(10); W(STOP_PIN_LOW) = PIN_IN(PIN(0));
    count_from_here(EV_PERIODEND, 1, 2); sleep_us(5000); W(STOP_PERIODS_AFTER) = counted();
    clear_events(); start(0); sleep_us(2500); W(RESTARTED) = R32(EV_PERIODEND); stop();
    s0[0] = F; setup(COMMON, 1, 1, 0); OUTSET(PIN(0)); start(0); sleep_us(1500); x = PIN_IN(PIN(0)); stop(); sleep_us(10); W(STOP_PIN_HIGH) = x | PIN_IN(PIN(0)) << 1; OUTCLR(PIN(0));
    R32(EV_STOPPED) = 0; T_STOP = 1; sleep_us(3000); W(STOP_IDLE) = R32(EV_STOPPED);

    /* ---- NextStep ---- */
    s0[0] = 200 | F; s0[1] = 600 | F; setup(COMMON | NEXT, 2, 1, 0);
    count_from_here(EV_PERIODEND, 1, 2); T_NEXTSTEP = 1; sleep_us(3000); W(NEXT_NOT_RUNNING) = counted();
    clear_events(); start(0); W(NEXT_BEFORE) = high_us(PIN(0), MS); sleep_us(5000); W(NEXT_STAYS) = high_us(PIN(0), MS);
    T_NEXTSTEP = 1; sleep_us(2000); W(NEXT_AFTER) = high_us(PIN(0), MS); stop();

    /* ---- events and interrupts ---- */
    setup(COMMON, 2, 2, 1); W(EVENTS_CLEAR) = R32(EV_STOPPED) | R32(EV_SEQSTARTED(0)) | R32(EV_SEQSTARTED(1)) | R32(EV_SEQEND(0)) | R32(EV_SEQEND(1)) | R32(EV_PERIODEND) | R32(EV_LOOPSDONE);
    start(0); WAIT(R32(EV_LOOPSDONE) && R32(EV_SEQEND(1))); stop();
    W(INT_BITS) = int_bits(PWM, 28, 0xFE);
    set_vector(16 + 28, on_irq); irq_unpend(28); irqs_allowed(); irq_on(28); sleep_us(5); W(HANDLER_BEFORE) = handler_runs;
    R32(PWM + 0x304u) = 1u << 6; sleep_us(5); W(HANDLER_RUNS) = handler_runs; irq_off(28);

    /* ---- left running for the runner's eyes: 100, 300, 500 and 700 us of 1000 ---- */
    s0[0] = 100 | F; s0[1] = 300 | F; s0[2] = 500 | F; s0[3] = 300; setup(INDIVIDUAL, 4, 4, 0); start(0);
    done();
    return 0;
}
