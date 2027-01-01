/* UARTE0 (and for runs whose bytes the runner needn't see UARTE1) of the nRF52840, from the product specification's chapter UARTE.
   UARTE0: TXD P0.06, RXD P0.08. The runner types at fixed times (`inputs`); every receiver is ready well before. */
#define WAIT_LOOPS 12000000u
#define WORDS(X) X(RESET_BAUDRATE) X(RESET_STATE) X(RESET_PSEL) \
    X(TX_EVENTS) X(TX_AMOUNT) X(TX_TXDRDYS) X(TX_STOPPED) X(TX2_STARTED) X(TX2_AMOUNT) X(TX_BYTES50_US) X(TX1M_BYTES50_US) X(TX1M_ALL_US) X(TX_PARITY_US) X(TX_PARITY_STOP2_US) \
    X(STOPTX_EVENTS) X(STOPTX_AMOUNT) X(STOPTX_SILENT) X(DISABLED_EVENTS) \
    X(RX_STARTED) X(RX_ENDRX) X(RX_AMOUNT) X(RX_DATA0) X(RX_DATA1) X(RX_RXDRDYS) X(RX_STOP_RXTO) \
    X(CHAIN_0) X(CHAIN_1) X(CHAIN_2) X(CHAIN_ENDS) X(CHAIN_SPARE_KEPT) X(CHAIN_AMOUNT) X(CHAIN_BYTES10_US) \
    X(PART_BEFORE_STOP) X(PART_EVENTS) X(PART_AMOUNT) X(PART_DATA0) X(PART_DATA1) X(PART_GUARD) X(PART_RXTO_US) X(PART_ORDER) \
    X(SHORT_STOP_RXTO) X(SHORT_STOP_DATA) X(SHORT_STOP_GUARD) X(FLUSH_ENDRX) X(FLUSH_AMOUNT) X(FLUSH_DATA) X(FLUSH_EMPTY_ENDRX) X(FLUSH_EMPTY_AMOUNT) \
    X(RX1M_DATA0) X(RX1M_BYTES7_US) X(OFF_RXDRDYS) X(AFTER_OFF_DATA) X(AFTER_OFF_AMOUNT) X(ERRORS) \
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
#define U0 0x40002000u
#define U1 0x40028000u
#define T_STARTRX 0x000u
#define T_STOPRX  0x004u
#define T_STARTTX 0x008u
#define T_STOPTX  0x00Cu
#define T_FLUSHRX 0x02Cu
#define RXDRDY    0x108u
#define ENDRX     0x110u
#define TXDRDY    0x11Cu
#define ENDTX     0x120u
#define ERROR     0x124u
#define RXTO      0x144u
#define RXSTARTED 0x14Cu
#define TXSTARTED 0x150u
#define TXSTOPPED 0x158u
#define SHORTS    0x200u
#define ERRORSRC  0x480u
#define ENABLE    0x500u
#define PSEL_RTS  0x508u
#define PSEL_TXD  0x50Cu
#define PSEL_CTS  0x510u
#define PSEL_RXD  0x514u
#define BAUDRATE  0x524u
#define RX_PTR    0x534u
#define RX_MAXCNT 0x538u
#define RX_AMOUNT 0x53Cu
#define TX_PTR    0x544u
#define TX_MAXCNT 0x548u
#define TX_AMOUNT 0x54Cu
#define CONFIG    0x56Cu
#define B115200   0x01D60000u
#define B1M       0x10000000u
#define A(p) ((uint32_t)(uintptr_t)(p))

static volatile uint8_t tx[64], rx[32], rx2[32];
static volatile uint32_t handler_runs;
static void on_irq(void) { handler_runs++; R32(U0 + 0x308u) = 0xFFFFFFFFu; R32(U0 + ENDTX) = 0; (void)R32(U0 + ENDTX); }

static void clear_events(uint32_t u) { for (uint32_t o = 0x100; o <= 0x158; o += 4) if (o != 0x10C && o != 0x114 && o != 0x118 && o != 0x148 && o != 0x154 && !(o >= 0x128 && o <= 0x140)) R32(u + o) = 0; (void)R32(u + ENDRX); }
static uint32_t four(volatile uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static void send(uint32_t u, uint32_t n) { R32(u + ENDTX) = 0; R32(u + TX_PTR) = A(tx); R32(u + TX_MAXCNT) = n; R32(u + T_STARTTX) = 1; WAIT(R32(u + ENDTX)); }
static void stop_tx(uint32_t u) { R32(u + TXSTOPPED) = 0; R32(u + T_STOPTX) = 1; WAIT(R32(u + TXSTOPPED)); }
static void receive(volatile uint8_t *to, uint32_t n)
{
    for (int i = 0; i < 32; i++) rx[i] = rx2[i] = 0xEE;
    clear_events(U0); R32(U0 + RX_PTR) = A(to); R32(U0 + RX_MAXCNT) = n; R32(U0 + T_STARTRX) = 1; WAIT(R32(U0 + RXSTARTED));
}
static void stop_rx(void) { R32(U0 + RXTO) = 0; R32(U0 + T_STOPRX) = 1; WAIT(R32(U0 + RXTO)); }
static void speed(uint32_t u, uint32_t b, uint32_t config) { R32(u + ENABLE) = 0; R32(u + BAUDRATE) = b; R32(u + CONFIG) = config; R32(u + ENABLE) = 8; }
/* us between the 2nd and the 52nd TXDRDY of 60 bytes */
static uint32_t fifty(uint32_t u) { count_from_here(u + TXDRDY, 2, 52); send(u, 60); stop_tx(u); return in_us(count_gap()); }

int main(void)
{
    uint32_t x;
    W(RESET_BAUDRATE) = R32(U0 + BAUDRATE); W(RESET_PSEL) = R32(U0 + PSEL_RTS) & R32(U0 + PSEL_TXD) & R32(U0 + PSEL_CTS) & R32(U0 + PSEL_RXD);
    W(RESET_STATE) = R32(U0 + ENABLE) | R32(U0 + SHORTS) | R32(U0 + ERRORSRC) | R32(U0 + CONFIG) | R32(U0 + RX_MAXCNT) | R32(U0 + TX_MAXCNT) | R32(U0 + RX_AMOUNT) | R32(U0 + TX_AMOUNT) | R32(U0 + 0x300u);
    handler_runs = 0;
    hfxo_on(); clock_on();
    OUTSET(6); PIN_CNF(6) = 1; PIN_CNF(8) = 3u << 2; OUTSET(33); PIN_CNF(33) = 1;
    R32(U0 + PSEL_TXD) = 6; R32(U0 + PSEL_RXD) = 8; R32(U1 + PSEL_TXD) = 33;
    speed(U0, B115200, 0);

    /* ---- sending on UARTE0: "Nordic", then "ABCD" + "EFGH" with the second buffer given early, then 60 and 60 bytes ---- */
    tx[0] = 'N'; tx[1] = 'o'; tx[2] = 'r'; tx[3] = 'd'; tx[4] = 'i'; tx[5] = 'c';
    clear_events(U0); count_from_here(U0 + TXDRDY, 1, 2); send(U0, 6);
    W(TX_EVENTS) = R32(U0 + TXSTARTED) | R32(U0 + TXDRDY) << 1 | R32(U0 + ENDTX) << 2 | R32(U0 + TXSTOPPED) << 3 | R32(U0 + RXSTARTED) << 4 | R32(U0 + RXDRDY) << 5;
    W(TX_AMOUNT) = R32(U0 + TX_AMOUNT); sleep_us(200); W(TX_TXDRDYS) = counted(); stop_tx(U0); W(TX_STOPPED) = R32(U0 + TXSTOPPED);
    for (uint32_t i = 0; i < 8; i++) tx[i] = (uint8_t)('A' + i);
    clear_events(U0); R32(U0 + TX_PTR) = A(tx); R32(U0 + TX_MAXCNT) = 4; R32(U0 + T_STARTTX) = 1; WAIT(R32(U0 + TXSTARTED)); R32(U0 + TX_PTR) = A(tx + 4);
    WAIT(R32(U0 + ENDTX)); R32(U0 + ENDTX) = 0; R32(U0 + TXSTARTED) = 0; R32(U0 + T_STARTTX) = 1; WAIT(R32(U0 + ENDTX)); W(TX2_STARTED) = R32(U0 + TXSTARTED); W(TX2_AMOUNT) = R32(U0 + TX_AMOUNT); stop_tx(U0);
    for (uint32_t i = 0; i < 64; i++) tx[i] = (uint8_t)(i * 7u);
    W(TX_BYTES50_US) = fifty(U0);
    speed(U0, B1M, 0); ppi(0, U0 + TXSTARTED, CAPTURE(0)); ppi(1, U0 + ENDTX, CAPTURE(1));
    W(TX1M_BYTES50_US) = fifty(U0); W(TX1M_ALL_US) = in_us(CC(1) - CC(0)); ppi_off(0); ppi_off(1);

    /* ---- sending on UARTE1: longer frames, and STOPTX in the middle ---- */
    speed(U1, B1M, 7u << 1); W(TX_PARITY_US) = fifty(U1);
    speed(U1, B1M, 7u << 1 | 1u << 4); W(TX_PARITY_STOP2_US) = fifty(U1);
    speed(U1, B115200, 0); clear_events(U1);
    R32(U1 + TX_PTR) = A(tx); R32(U1 + TX_MAXCNT) = 60; R32(U1 + T_STARTTX) = 1; WAIT(R32(U1 + TXSTARTED)); sleep_us(1000); R32(U1 + T_STOPTX) = 1; WAIT(R32(U1 + TXSTOPPED));
    W(STOPTX_EVENTS) = R32(U1 + TXSTOPPED) | R32(U1 + ENDTX) << 1; W(STOPTX_AMOUNT) = R32(U1 + TX_AMOUNT);
    sleep_us(1000); count_from_here(U1 + TXDRDY, 1, 2); sleep_us(1000); W(STOPTX_SILENT) = counted();
    R32(U1 + ENABLE) = 0; clear_events(U1); R32(U1 + T_STARTTX) = 1; sleep_us(1000); W(DISABLED_EVENTS) = R32(U1 + TXSTARTED) | R32(U1 + TXDRDY) | R32(U1 + ENDTX);

    /* ---- five bytes into a buffer of five (100 ms) ---- */
    speed(U0, B115200, 0); R32(U0 + ERRORSRC) = 15;
    count_from_here(U0 + RXDRDY, 1, 2); receive(rx, 5); W(RX_STARTED) = R32(U0 + RXSTARTED) | R32(U0 + ENDRX) << 1 | R32(U0 + RXDRDY) << 2;
    WAIT(R32(U0 + ENDRX)); W(RX_ENDRX) = R32(U0 + ENDRX); W(RX_AMOUNT) = R32(U0 + RX_AMOUNT); W(RX_DATA0) = four(rx); W(RX_DATA1) = four(rx + 4); W(RX_RXDRDYS) = counted();
    stop_rx(); W(RX_STOP_RXTO) = R32(U0 + RXTO);

    /* ---- three buffers of four, chained by ENDRX_STARTRX (130 ms) ---- */
    receive(rx, 4); R32(U0 + SHORTS) = 1u << 5; R32(U0 + RX_PTR) = A(rx + 8); R32(U0 + RXSTARTED) = 0; count_from_here(U0 + RXDRDY, 2, 12);
    x = 0; R32(U0 + ENDRX) = 0;
    WAIT(R32(U0 + RXSTARTED)); R32(U0 + RXSTARTED) = 0; R32(U0 + RX_PTR) = A(rx + 16); x += R32(U0 + ENDRX); R32(U0 + ENDRX) = 0;
    WAIT(R32(U0 + RXSTARTED)); R32(U0 + RXSTARTED) = 0; R32(U0 + RX_PTR) = A(rx2); x += R32(U0 + ENDRX); R32(U0 + ENDRX) = 0;
    WAIT(R32(U0 + RXSTARTED)); x += R32(U0 + ENDRX); W(CHAIN_AMOUNT) = R32(U0 + RX_AMOUNT); R32(U0 + SHORTS) = 0; W(CHAIN_ENDS) = x;
    W(CHAIN_0) = four(rx); W(CHAIN_1) = four(rx + 8); W(CHAIN_2) = four(rx + 16); W(CHAIN_SPARE_KEPT) = four(rx2); W(CHAIN_BYTES10_US) = in_us(count_gap());
    stop_rx();

    /* ---- six bytes into a buffer of sixteen, then STOPRX (160 ms) ---- */
    receive(rx, 16); count_from_here(U0 + RXDRDY, 1, 6); WAIT(count_reached_2()); sleep_us(200); W(PART_BEFORE_STOP) = R32(U0 + ENDRX) | R32(U0 + RXTO) << 1;
    ppi(0, U0 + ENDRX, CAPTURE(0)); ppi(1, U0 + RXTO, CAPTURE(1));
    x = now(); stop_rx(); R32(PPI + 0x508u) = 3;
    W(PART_EVENTS) = R32(U0 + ENDRX) | R32(U0 + RXTO) << 1; W(PART_AMOUNT) = R32(U0 + RX_AMOUNT); W(PART_DATA0) = four(rx); W(PART_DATA1) = four(rx + 4); W(PART_GUARD) = rx[8];
    W(PART_RXTO_US) = in_us(CC(1) - x); W(PART_ORDER) = CC(0) - x <= CC(1) - x;

    /* ---- seven bytes, a buffer of four and ENDRX_STOPRX: three are left in the FIFO (190 ms) ---- */
    receive(rx, 4); R32(U0 + SHORTS) = 1u << 6; WAIT(R32(U0 + RXTO)); W(SHORT_STOP_RXTO) = R32(U0 + RXTO) | R32(U0 + ENDRX) << 1; R32(U0 + SHORTS) = 0;
    W(SHORT_STOP_DATA) = four(rx); W(SHORT_STOP_GUARD) = rx[4];
    R32(U0 + ENDRX) = 0; R32(U0 + RX_PTR) = A(rx2); R32(U0 + RX_MAXCNT) = 8; R32(U0 + T_FLUSHRX) = 1; WAIT(R32(U0 + ENDRX));
    W(FLUSH_ENDRX) = R32(U0 + ENDRX); W(FLUSH_AMOUNT) = R32(U0 + RX_AMOUNT); W(FLUSH_DATA) = four(rx2);
    R32(U0 + ENDRX) = 0; R32(U0 + T_FLUSHRX) = 1; WAIT(R32(U0 + ENDRX)); W(FLUSH_EMPTY_ENDRX) = R32(U0 + ENDRX); W(FLUSH_EMPTY_AMOUNT) = R32(U0 + RX_AMOUNT);

    /* ---- ten bytes at 1 Mbaud (220 ms), three while the receiver is off (250 ms), one after it is on again (290 ms) ---- */
    speed(U0, B1M, 0); receive(rx, 10); count_from_here(U0 + RXDRDY, 2, 9); WAIT(R32(U0 + ENDRX)); W(RX1M_DATA0) = four(rx + 6); W(RX1M_BYTES7_US) = in_us(count_gap()); stop_rx();
    speed(U0, B115200, 0); clear_events(U0); count_from_here(U0 + RXDRDY, 1, 2); sleep_us(40000); W(OFF_RXDRDYS) = counted();
    receive(rx, 1); WAIT(R32(U0 + ENDRX)); W(AFTER_OFF_DATA) = rx[0]; W(AFTER_OFF_AMOUNT) = R32(U0 + RX_AMOUNT);
    W(ERRORS) = R32(U0 + ERROR) | R32(U0 + ERRORSRC) << 4; stop_rx();

    /* ---- events and interrupts: RXDRDY, ENDRX, RXTO and RXSTARTED are still set, the rest is added ---- */
    tx[0] = '!'; send(U0, 1); stop_tx(U0);
    W(INT_BITS) = int_bits(U0, 2, 1u << 2 | 1u << 4 | 1u << 7 | 1u << 8 | 1u << 17 | 1u << 19 | 1u << 20 | 1u << 22);
    set_vector(16 + 2, on_irq); irq_unpend(2); irqs_allowed(); irq_on(2); sleep_us(5); W(HANDLER_BEFORE) = handler_runs;
    R32(U0 + 0x304u) = 1u << 8; sleep_us(5); W(HANDLER_RUNS) = handler_runs; irq_off(2);
    clear_events(U0); W(EVENTS_CLEAR) = R32(U0 + RXDRDY) | R32(U0 + ENDRX) | R32(U0 + RXTO) | R32(U0 + RXSTARTED) | R32(U0 + TXDRDY) | R32(U0 + ENDTX) | R32(U0 + TXSTARTED) | R32(U0 + TXSTOPPED);
    R32(U0 + ENABLE) = 0;
    done();
    return 0;
}
