/* TWIM0 of the nRF52840, from the product specification's chapter TWIM. SCL P0.27, SDA P0.26, pull-ups on.
   Partner (see `i2c`): an LM75-type sensor at 0x48, its temperature register (pointer 0) reads 0x19 0x00, its over-temperature register (pointer 3) can be written; nobody at 0x50. */
#define WORDS(X) X(RESET_FREQUENCY) X(RESET_STATE) X(RESET_PSEL) \
    X(TX_EVENTS) X(TX_AMOUNT) X(TX_ERRORSRC) X(RX_EVENTS) X(RX_DATA) X(RX_AMOUNT) X(RX_GUARD) X(RX1_DATA) X(RX1_AMOUNT) X(RX1_LASTRX) \
    X(TXRX_DATA) X(TXRX_STOPS) X(TXRX_AMOUNTS) X(TXRX_EVENTS) X(WRITE3_AMOUNT) X(WRITE3_READ) \
    X(NO_STOP_BY_ITSELF) X(STOP_AFTER_TX) \
    X(T100_US) X(T250_US) X(T400_US) X(LASTTX_US) X(LASTRX_US) \
    X(NACK_EVENTS) X(NACK_ERRORSRC) X(NACK_STOPPED) X(NACK_TX_AMOUNT) X(ERRORSRC_ZERO_KEEPS) X(ERRORSRC_CLEARED) X(NACK_RX_ERRORSRC) X(NACK_RX_BUFFER) X(AFTER_NACK) \
    X(SUSP_EVENT) X(SUSP_LASTTX) X(SUSP_STOPPED) X(SUSP_RESUMED) X(SUSP_AMOUNT) X(SUSP_IDLE) \
    X(LASTTX_SUSPEND_EVENTS) X(SUSP_RESTART_DATA) X(LASTRX_SUSPEND_EVENTS) X(LASTRX_STARTTX_EVENTS) X(LASTRX_STARTTX_DATA) \
    X(DB_FIRST) X(DB_OTHER_KEPT) X(DB_SECOND) X(LIST_DATA) X(STOP_IDLE) X(DISABLED_EVENTS) \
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
#define TWI 0x40003000u
#define T_STARTRX R32(TWI + 0x000u)
#define T_STARTTX R32(TWI + 0x008u)
#define T_STOP    R32(TWI + 0x014u)
#define T_SUSPEND R32(TWI + 0x01Cu)
#define T_RESUME  R32(TWI + 0x020u)
#define EV_STOPPED   (TWI + 0x104u)
#define EV_ERROR     (TWI + 0x124u)
#define EV_SUSPENDED (TWI + 0x148u)
#define EV_RXSTARTED (TWI + 0x14Cu)
#define EV_TXSTARTED (TWI + 0x150u)
#define EV_LASTRX    (TWI + 0x15Cu)
#define EV_LASTTX    (TWI + 0x160u)
#define SHORTS    R32(TWI + 0x200u)
#define ERRORSRC  R32(TWI + 0x4C4u)
#define ENABLE    R32(TWI + 0x500u)
#define PSEL_SCL  R32(TWI + 0x508u)
#define PSEL_SDA  R32(TWI + 0x50Cu)
#define FREQUENCY R32(TWI + 0x524u)
#define RX_PTR    R32(TWI + 0x534u)
#define RX_MAXCNT R32(TWI + 0x538u)
#define RX_AMOUNT R32(TWI + 0x53Cu)
#define RX_LIST   R32(TWI + 0x540u)
#define TX_PTR    R32(TWI + 0x544u)
#define TX_MAXCNT R32(TWI + 0x548u)
#define TX_AMOUNT R32(TWI + 0x54Cu)
#define TX_LIST   R32(TWI + 0x550u)
#define ADDRESS   R32(TWI + 0x588u)
enum { LASTTX_STARTRX = 1 << 7, LASTTX_SUSPEND = 1 << 8, LASTTX_STOP = 1 << 9, LASTRX_STARTTX = 1 << 10, LASTRX_SUSPEND = 1 << 11, LASTRX_STOP = 1 << 12 };
#define K100 0x01980000u
#define K250 0x04000000u
#define K400 0x06400000u
/* bits of events(): */
enum { E_STOPPED = 1, E_ERROR = 2, E_SUSPENDED = 4, E_RXSTARTED = 8, E_TXSTARTED = 16, E_LASTRX = 32, E_LASTTX = 64 };

static volatile uint8_t tx[8], rx[8], rx2[8];
static volatile uint32_t handler_runs;
static void on_irq(void) { handler_runs++; R32(TWI + 0x308u) = 0xFFFFFFFFu; R32(EV_STOPPED) = 0; (void)R32(EV_STOPPED); }

static uint32_t events(void)
{
    return R32(EV_STOPPED) | R32(EV_ERROR) << 1 | R32(EV_SUSPENDED) << 2 | R32(EV_RXSTARTED) << 3 | R32(EV_TXSTARTED) << 4 | R32(EV_LASTRX) << 5 | R32(EV_LASTTX) << 6;
}
static void clear_events(void)
{
    R32(EV_STOPPED) = 0; R32(EV_ERROR) = 0; R32(EV_SUSPENDED) = 0; R32(EV_RXSTARTED) = 0; R32(EV_TXSTARTED) = 0; R32(EV_LASTRX) = 0; R32(EV_LASTTX) = 0; (void)R32(EV_LASTTX);
}
static void fill(void) { for (int i = 0; i < 8; i++) rx[i] = rx2[i] = 0xEE; }
static void prepare(uint32_t shorts, uint32_t ntx, uint32_t nrx)
{
    SHORTS = shorts; TX_PTR = (uint32_t)(uintptr_t)tx; TX_MAXCNT = ntx; RX_PTR = (uint32_t)(uintptr_t)rx; RX_MAXCNT = nrx; ERRORSRC = 7; clear_events();
}
static void wait_stop(void) { WAIT(R32(EV_STOPPED)); }
static void stop(void) { R32(EV_STOPPED) = 0; T_STOP = 1; wait_stop(); }
static uint32_t two(volatile uint8_t *p) { return (uint32_t)p[0] << 8 | p[1]; }
static void speed(uint32_t f) { ENABLE = 0; FREQUENCY = f; ENABLE = 6; }
/* A write of three bytes at a given speed: us from the task to STOPPED, LASTTX in CC[1]. The register is the writable one, at its usual value. */
static uint32_t write3(uint32_t f)
{
    speed(f); tx[0] = 3; tx[1] = 0x50; tx[2] = 0x00; prepare(LASTTX_STOP, 3, 0);
    ppi(0, EV_STOPPED, CAPTURE(0)); ppi(1, EV_LASTTX, CAPTURE(1)); ppi(2, TMR + 0x148u, TWI + 0x008u);
    CC(2) = now() + 320u; wait_stop(); R32(PPI + 0x508u) = 7;
    return in_us(CC(0) - CC(2));
}

int main(void)
{
    W(RESET_FREQUENCY) = FREQUENCY; W(RESET_PSEL) = PSEL_SCL & PSEL_SDA;
    W(RESET_STATE) = ENABLE | SHORTS | ERRORSRC | ADDRESS | RX_MAXCNT | TX_MAXCNT | RX_AMOUNT | TX_AMOUNT | RX_LIST | TX_LIST | R32(TWI + 0x300u);
    handler_runs = 0;
    hfxo_on(); clock_on();
    PIN_CNF(27) = 6u << 8 | 3u << 2; PIN_CNF(26) = 6u << 8 | 3u << 2;     /* inputs, pull-up, S0D1 */
    PSEL_SCL = 27; PSEL_SDA = 26; FREQUENCY = K100; ADDRESS = 0x48; ENABLE = 6;
    fill();

    /* ---- write the pointer, read two bytes, read one ---- */
    tx[0] = 0; prepare(LASTTX_STOP, 1, 0); T_STARTTX = 1; wait_stop();
    W(TX_EVENTS) = events(); W(TX_AMOUNT) = TX_AMOUNT; W(TX_ERRORSRC) = ERRORSRC;
    prepare(LASTRX_STOP, 0, 2); T_STARTRX = 1; wait_stop();
    W(RX_EVENTS) = events(); W(RX_DATA) = two(rx); W(RX_AMOUNT) = RX_AMOUNT; W(RX_GUARD) = rx[2];
    fill(); prepare(LASTRX_STOP, 0, 1); T_STARTRX = 1; wait_stop();
    W(RX1_DATA) = two(rx); W(RX1_AMOUNT) = RX_AMOUNT; W(RX1_LASTRX) = R32(EV_LASTRX);

    /* ---- write then read with a repeated start, by shortcut ---- */
    fill(); tx[0] = 0; prepare(LASTTX_STARTRX | LASTRX_STOP, 1, 2); count_from_here(EV_STOPPED, 1, 2); T_STARTTX = 1; wait_stop(); sleep_us(500);
    W(TXRX_DATA) = two(rx); W(TXRX_STOPS) = counted(); W(TXRX_AMOUNTS) = TX_AMOUNT << 4 | RX_AMOUNT; W(TXRX_EVENTS) = events();

    /* ---- three bytes out: a register that keeps them ---- */
    tx[0] = 3; tx[1] = 0x1E; tx[2] = 0x00; prepare(LASTTX_STOP, 3, 0); T_STARTTX = 1; wait_stop(); W(WRITE3_AMOUNT) = TX_AMOUNT | R32(EV_ERROR) << 8;
    fill(); prepare(LASTTX_STARTRX | LASTRX_STOP, 1, 2); T_STARTTX = 1; wait_stop(); W(WRITE3_READ) = two(rx);

    /* ---- nothing stops it but STOP ---- */
    tx[0] = 0; prepare(0, 1, 0); T_STARTTX = 1; WAIT(R32(EV_LASTTX)); sleep_us(2000); W(NO_STOP_BY_ITSELF) = events(); stop(); W(STOP_AFTER_TX) = R32(EV_STOPPED);

    /* ---- time ---- */
    W(T100_US) = write3(K100); W(LASTTX_US) = in_us(CC(1) - CC(2));
    W(T250_US) = write3(K250); W(T400_US) = write3(K400);
    speed(K100); tx[0] = 0; prepare(LASTTX_STOP, 1, 0); T_STARTTX = 1; wait_stop();
    fill(); prepare(LASTRX_STOP, 0, 2); ppi(1, EV_LASTRX, CAPTURE(1)); ppi(2, TMR + 0x148u, TWI); CC(2) = now() + 320u; wait_stop(); R32(PPI + 0x508u) = 7;
    W(LASTRX_US) = in_us(CC(1) - CC(2));

    /* ---- nobody there ---- */
    ADDRESS = 0x50; tx[0] = 0; prepare(0, 2, 0); T_STARTTX = 1; WAIT(R32(EV_ERROR)); sleep_us(1000);
    W(NACK_EVENTS) = events() & (E_STOPPED | E_ERROR | E_SUSPENDED | E_RXSTARTED | E_TXSTARTED); W(NACK_ERRORSRC) = ERRORSRC; W(NACK_TX_AMOUNT) = TX_AMOUNT;
    stop(); W(NACK_STOPPED) = R32(EV_STOPPED);
    ERRORSRC = 0; W(ERRORSRC_ZERO_KEEPS) = ERRORSRC; ERRORSRC = 2; W(ERRORSRC_CLEARED) = ERRORSRC;
    fill(); prepare(0, 0, 2); T_STARTRX = 1; WAIT(R32(EV_ERROR)); stop(); W(NACK_RX_ERRORSRC) = ERRORSRC; W(NACK_RX_BUFFER) = two(rx);
    ADDRESS = 0x48; fill(); tx[0] = 0; prepare(LASTTX_STARTRX | LASTRX_STOP, 1, 2); T_STARTTX = 1; wait_stop(); W(AFTER_NACK) = two(rx) | R32(EV_ERROR) << 16;

    /* ---- SUSPEND in the address byte; RESUME lets the rest through ---- */
    tx[0] = 3; tx[1] = 0x50; tx[2] = 0x00; prepare(LASTTX_STOP, 3, 0); T_STARTTX = 1; WAIT(R32(EV_TXSTARTED)); T_SUSPEND = 1; WAIT(R32(EV_SUSPENDED)); W(SUSP_EVENT) = R32(EV_SUSPENDED);
    sleep_us(2000); W(SUSP_LASTTX) = R32(EV_LASTTX); W(SUSP_STOPPED) = R32(EV_STOPPED);
    T_RESUME = 1; wait_stop(); W(SUSP_RESUMED) = R32(EV_STOPPED) | R32(EV_LASTTX) << 1 | R32(EV_ERROR) << 2; W(SUSP_AMOUNT) = TX_AMOUNT;
    clear_events(); SHORTS = 0; T_SUSPEND = 1; sleep_us(1000); W(SUSP_IDLE) = R32(EV_SUSPENDED);

    /* ---- the other shortcuts ---- */
    fill(); tx[0] = 0; prepare(LASTTX_SUSPEND | LASTRX_STOP, 1, 2); T_STARTTX = 1; WAIT(R32(EV_SUSPENDED)); sleep_us(1000); W(LASTTX_SUSPEND_EVENTS) = events();
    T_STARTRX = 1; T_RESUME = 1; wait_stop(); W(SUSP_RESTART_DATA) = two(rx);
    prepare(LASTRX_SUSPEND, 0, 2); T_STARTRX = 1; WAIT(R32(EV_SUSPENDED)); sleep_us(1000); W(LASTRX_SUSPEND_EVENTS) = events(); T_RESUME = 1; stop();
    fill(); prepare(LASTRX_STARTTX | LASTTX_STOP, 1, 2); T_STARTRX = 1; wait_stop(); W(LASTRX_STARTTX_EVENTS) = events(); W(LASTRX_STARTTX_DATA) = two(rx);

    /* ---- RXD.PTR for the next transfer may be written after RXSTARTED ---- */
    fill(); prepare(LASTRX_STOP, 0, 2); T_STARTRX = 1; WAIT(R32(EV_RXSTARTED)); RX_PTR = (uint32_t)(uintptr_t)rx2; wait_stop();
    W(DB_FIRST) = two(rx); W(DB_OTHER_KEPT) = two(rx2); clear_events(); T_STARTRX = 1; wait_stop(); W(DB_SECOND) = two(rx2);
    /* ---- array list: the second transfer lands behind the first ---- */
    fill(); RX_LIST = 1; prepare(LASTRX_STOP, 0, 2); T_STARTRX = 1; wait_stop(); R32(EV_STOPPED) = 0; T_STARTRX = 1; wait_stop(); RX_LIST = 0;
    W(LIST_DATA) = two(rx) << 16 | two(rx + 2);

    clear_events(); T_STOP = 1; sleep_us(1000); W(STOP_IDLE) = R32(EV_STOPPED);
    ENABLE = 0; prepare(LASTTX_STOP, 1, 0); T_STARTTX = 1; sleep_us(1000); W(DISABLED_EVENTS) = events(); ENABLE = 6;

    /* ---- events and interrupts: every event once, left set ---- */
    prepare(LASTTX_SUSPEND | LASTRX_STOP, 1, 2); W(EVENTS_CLEAR) = events();
    T_STARTTX = 1; WAIT(R32(EV_SUSPENDED)); T_STARTRX = 1; T_RESUME = 1; wait_stop();
    SHORTS = 0; ADDRESS = 0x50; T_STARTTX = 1; WAIT(R32(EV_ERROR)); R32(EV_STOPPED) = 0; T_STOP = 1; wait_stop();
    W(INT_BITS) = int_bits(TWI, 3, 1u << 1 | 1u << 9 | 1u << 18 | 1u << 19 | 1u << 20 | 1u << 23 | 1u << 24);
    set_vector(16 + 3, on_irq); irq_unpend(3); irqs_allowed(); irq_on(3); sleep_us(5); W(HANDLER_BEFORE) = handler_runs;
    R32(TWI + 0x304u) = 1u << 1; sleep_us(5); W(HANDLER_RUNS) = handler_runs; irq_off(3);
    ENABLE = 0;
    done();
    return 0;
}
