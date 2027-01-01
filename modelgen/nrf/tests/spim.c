/* SPIM0 of the nRF52840, from the product specification's chapter SPIM. SCK P0.19, MOSI P0.20, MISO P0.21, nothing connected:
   MISO is held by the chip's own pull-up or pull-down, so received bytes are 0xFF or 0x00. What goes out on MOSI is for the runner (`spim0`). */
#define WORDS(X) X(RESET_FREQUENCY) X(RESET_STATE) X(RESET_PSEL) \
    X(XFER_EVENTS) X(XFER_AMOUNTS) X(RX_PULLED_UP) X(RX_PULLED_DOWN) X(RX_GUARD) \
    X(TX_ONLY_END) X(TX_ONLY_AMOUNTS) X(RX_ONLY_END) X(RX_ONLY_AMOUNTS) X(RX_ONLY_DATA) X(ORC_AMOUNTS) X(ORC_RX) X(SHORT_RX_AMOUNTS) X(SHORT_RX_DATA) X(SHORT_RX_GUARD) \
    X(ENDTX_US) X(ENDRX_US) X(END_US) X(T250K_US) X(T1M_US) X(T8M_US) X(FREQUENCIES) \
    X(DB_FIRST) X(DB_OTHER_KEPT) X(DB_SECOND) X(LIST_1) X(LIST_2) X(LIST_3) X(LIST_GUARD) X(NO_LIST_SAME) \
    X(NO_SHORT_ENDS) X(SHORT_ENDS) X(SHORT_LIST_FILLED) \
    X(STOP_EVENTS) X(STOP_TX_AMOUNT) X(STOP_RX_AMOUNT) X(STOP_DATA) X(STOP_IDLE) X(SUSP_END) X(SUSP_RESUMED) X(SUSP_AMOUNTS) \
    X(DISABLED_EVENTS) X(EVENTS_CLEAR) X(INT_BITS) X(HANDLER_BEFORE) X(HANDLER_RUNS) X(SAME_PIN_LOOP)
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
#define SPI 0x40003000u
#define T_START   R32(SPI + 0x010u)
#define T_STOP    R32(SPI + 0x014u)
#define T_SUSPEND R32(SPI + 0x01Cu)
#define T_RESUME  R32(SPI + 0x020u)
#define EV_STOPPED (SPI + 0x104u)
#define EV_ENDRX   (SPI + 0x110u)
#define EV_END     (SPI + 0x118u)
#define EV_ENDTX   (SPI + 0x120u)
#define EV_STARTED (SPI + 0x14Cu)
#define SHORTS    R32(SPI + 0x200u)
#define ENABLE    R32(SPI + 0x500u)
#define PSEL_SCK  R32(SPI + 0x508u)
#define PSEL_MOSI R32(SPI + 0x50Cu)
#define PSEL_MISO R32(SPI + 0x510u)
#define FREQUENCY R32(SPI + 0x524u)
#define RX_PTR    R32(SPI + 0x534u)
#define RX_MAXCNT R32(SPI + 0x538u)
#define RX_AMOUNT R32(SPI + 0x53Cu)
#define RX_LIST   R32(SPI + 0x540u)
#define TX_PTR    R32(SPI + 0x544u)
#define TX_MAXCNT R32(SPI + 0x548u)
#define TX_AMOUNT R32(SPI + 0x54Cu)
#define TX_LIST   R32(SPI + 0x550u)
#define CONFIG    R32(SPI + 0x554u)
#define ORC       R32(SPI + 0x5C0u)
#define MISO_UP()   PIN_CNF(21) = 3u << 2
#define MISO_DOWN() PIN_CNF(21) = 1u << 2
#define GUARD 0x5Au
enum { M1 = 0x10000000, K125 = 0x02000000, K250 = 0x04000000, K500 = 0x08000000, M2 = 0x20000000, M4 = 0x40000000 };
#define M8 0x80000000u

static volatile uint8_t tx[104], rx[104];
static volatile uint32_t handler_runs;
static void on_irq(void) { handler_runs++; R32(SPI + 0x308u) = 0xFFFFFFFFu; R32(EV_END) = 0; (void)R32(EV_END); }

/* STARTED 1, ENDTX 2, ENDRX 4, END 8, STOPPED 16 */
static uint32_t events(void) { return R32(EV_STARTED) | R32(EV_ENDTX) << 1 | R32(EV_ENDRX) << 2 | R32(EV_END) << 3 | R32(EV_STOPPED) << 4; }
static void clear_events(void) { R32(EV_STARTED) = 0; R32(EV_ENDTX) = 0; R32(EV_ENDRX) = 0; R32(EV_END) = 0; R32(EV_STOPPED) = 0; (void)R32(EV_STOPPED); }
static void prepare(uint32_t ntx, uint32_t nrx)
{
    for (uint32_t i = 0; i < 104; i++) rx[i] = GUARD;
    SHORTS = 0; TX_PTR = (uint32_t)(uintptr_t)tx; TX_MAXCNT = ntx; RX_PTR = (uint32_t)(uintptr_t)rx; RX_MAXCNT = nrx; clear_events();
}
static void go(void) { R32(EV_END) = 0; T_START = 1; WAIT(R32(EV_END)); }
static uint32_t four(volatile uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static uint32_t amounts(void) { return TX_AMOUNT << 8 | RX_AMOUNT; }
/* us from STARTED to END for 100 bytes each way */
static uint32_t hundred(uint32_t f)
{
    FREQUENCY = f; prepare(100, 100); ppi(0, EV_STARTED, CAPTURE(0)); ppi(1, EV_END, CAPTURE(1)); go(); R32(PPI + 0x508u) = 3;
    return in_us(CC(1) - CC(0));
}

int main(void)
{
    uint32_t x;
    W(RESET_FREQUENCY) = FREQUENCY; W(RESET_PSEL) = PSEL_SCK & PSEL_MOSI & PSEL_MISO;
    W(RESET_STATE) = ENABLE | SHORTS | CONFIG | ORC | RX_MAXCNT | TX_MAXCNT | RX_AMOUNT | TX_AMOUNT | RX_LIST | TX_LIST | R32(SPI + 0x304u);
    handler_runs = 0;
    hfxo_on(); clock_on();
    for (uint32_t i = 0; i < 104; i++) tx[i] = (uint8_t)i;
    tx[0] = 0xC1; tx[1] = 0xC2; tx[2] = 0xC3; tx[3] = 0xC4;
    OUTCLR(19); OUTCLR(20); PIN_CNF(19) = 1; PIN_CNF(20) = 1; MISO_UP();
    PSEL_SCK = 19; PSEL_MOSI = 20; PSEL_MISO = 21; FREQUENCY = (uint32_t)M1; CONFIG = 0; ORC = 0x99; ENABLE = 7;

    /* ---- what the runner sees on MOSI first: C1C2C3C4, C1C2C3C4, C1C2C3, 999999, C1999999, C1C2C3C4 ---- */
    prepare(4, 4); go(); sleep_us(50); W(XFER_EVENTS) = events(); W(XFER_AMOUNTS) = amounts(); W(RX_PULLED_UP) = four(rx); W(RX_GUARD) = rx[4];
    MISO_DOWN(); sleep_us(50); prepare(4, 4); go(); W(RX_PULLED_DOWN) = four(rx);
    MISO_UP(); sleep_us(50);
    prepare(3, 0); go(); W(TX_ONLY_END) = R32(EV_END) | R32(EV_ENDTX) << 1; W(TX_ONLY_AMOUNTS) = amounts();
    prepare(0, 3); go(); W(RX_ONLY_END) = R32(EV_END) | R32(EV_ENDRX) << 1; W(RX_ONLY_AMOUNTS) = amounts(); W(RX_ONLY_DATA) = four(rx);
    prepare(1, 4); ppi(0, EV_STARTED, CAPTURE(0)); ppi(1, EV_ENDTX, CAPTURE(1)); go(); W(ENDTX_US) = in_us(CC(1) - CC(0)); W(ORC_AMOUNTS) = amounts(); W(ORC_RX) = four(rx);
    prepare(4, 2); ppi(1, EV_ENDRX, CAPTURE(1)); ppi(2, EV_END, CAPTURE(2)); go(); W(ENDRX_US) = in_us(CC(1) - CC(0)); W(END_US) = in_us(CC(2) - CC(0)); R32(PPI + 0x508u) = 7;
    W(SHORT_RX_AMOUNTS) = amounts(); W(SHORT_RX_DATA) = (uint32_t)rx[0] << 8 | rx[1]; W(SHORT_RX_GUARD) = rx[2];

    /* ---- time of 100 bytes ---- */
    W(T250K_US) = hundred(K250); W(T1M_US) = hundred(M1); W(T8M_US) = hundred(M8);
    {
        const uint32_t f[7] = { K125, K250, K500, M1, M2, M4, M8 };
        x = 0;
        for (uint32_t i = 0; i < 7; i++) { uint32_t t = hundred(f[i]), want = 6400u >> i; x |= (uint32_t)(t + 1u >= want && t <= want + want / 50u + 8u) << i; }
        W(FREQUENCIES) = x; FREQUENCY = (uint32_t)M1;
    }

    /* ---- the next buffer may be given once STARTED has come ---- */
    prepare(4, 2); R32(EV_END) = 0; T_START = 1; WAIT(R32(EV_STARTED)); RX_PTR = (uint32_t)(uintptr_t)(rx + 10); WAIT(R32(EV_END));
    W(DB_FIRST) = (uint32_t)rx[0] << 8 | rx[1]; W(DB_OTHER_KEPT) = (uint32_t)rx[10] << 8 | rx[11]; go(); W(DB_SECOND) = (uint32_t)rx[10] << 8 | rx[11];

    /* ---- array list ---- */
    prepare(2, 2); RX_LIST = 1; go(); W(LIST_1) = four(rx); go(); W(LIST_2) = four(rx + 2); go(); W(LIST_3) = four(rx + 4); W(LIST_GUARD) = rx[6]; RX_LIST = 0;
    prepare(2, 2); go(); go(); W(NO_LIST_SAME) = four(rx);

    /* ---- END_START: with and without, 5 ms of 4-byte transfers (32 us each and a little) ---- */
    prepare(4, 4); count_from_here(EV_END, 1, 2); go(); sleep_us(1000); W(NO_SHORT_ENDS) = counted();
    prepare(4, 4); RX_LIST = 1; SHORTS = 1u << 17; count_from_here(EV_END, 1, 5); T_START = 1; WAIT(count_reached_2()); SHORTS = 0; sleep_us(200); RX_LIST = 0;
    W(SHORT_ENDS) = counted();
    x = 0; for (int i = 0; i < 20; i++) x += rx[i] == 0xFF; W(SHORT_LIST_FILLED) = x;

    /* ---- STOP after 1 ms of 6.4, and with nothing running ---- */
    FREQUENCY = K125; prepare(100, 100); T_START = 1; WAIT(R32(EV_STARTED)); sleep_us(1000); T_STOP = 1; WAIT(R32(EV_STOPPED)); sleep_us(100);
    W(STOP_EVENTS) = events(); W(STOP_TX_AMOUNT) = TX_AMOUNT; W(STOP_RX_AMOUNT) = RX_AMOUNT;
    x = RX_AMOUNT; W(STOP_DATA) = x > 0 && x < 100 ? (uint32_t)rx[x - 1] << 8 | rx[x] : 0;
    clear_events(); T_STOP = 1; WAIT(R32(EV_STOPPED)); W(STOP_IDLE) = R32(EV_STOPPED);

    /* ---- SUSPEND and RESUME ---- */
    prepare(20, 20); T_START = 1; WAIT(R32(EV_STARTED)); sleep_us(200); T_SUSPEND = 1; sleep_us(10000); W(SUSP_END) = R32(EV_END) | R32(EV_ENDTX) << 1 | R32(EV_ENDRX) << 2;
    T_RESUME = 1; WAIT(R32(EV_END)); W(SUSP_RESUMED) = R32(EV_END) | R32(EV_ENDTX) << 1 | R32(EV_ENDRX) << 2; W(SUSP_AMOUNTS) = amounts();
    FREQUENCY = (uint32_t)M1;

    ENABLE = 0; prepare(4, 4); T_START = 1; sleep_us(1000); W(DISABLED_EVENTS) = events(); ENABLE = 7;

    /* ---- events and interrupts ---- */
    prepare(4, 4); W(EVENTS_CLEAR) = events(); go(); T_STOP = 1; WAIT(R32(EV_STOPPED));
    W(INT_BITS) = int_bits(SPI, 3, 1u << 1 | 1u << 4 | 1u << 6 | 1u << 8 | 1u << 19);
    set_vector(16 + 3, on_irq); irq_unpend(3); irqs_allowed(); irq_on(3); sleep_us(5); W(HANDLER_BEFORE) = handler_runs;
    R32(SPI + 0x304u) = 1u << 6; sleep_us(5); W(HANDLER_RUNS) = handler_runs; irq_off(3);

    /* ---- MISO on MOSI's own pin ---- */
    ENABLE = 0; PSEL_MISO = 20; PIN_CNF(20) = 1; ENABLE = 7; prepare(4, 4); go(); W(SAME_PIN_LOOP) = four(rx);
    ENABLE = 0;
    done();
    return 0;
}
