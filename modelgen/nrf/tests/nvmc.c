/* NVMC, UICR and FICR of the nRF52840, from the product specification's chapters NVMC, UICR and FICR.
   Test pages: 0x60000 to 0x62FFF. ERASEUICR also clears PSELRESET, REGOUT0 and APPROTECT: on a real chip run it from a chip without those settings. */
#define WORDS(X) X(READY_RESET) X(CONFIG_RESET) X(PARTIALCFG_RESET) X(ICACHE_RESET) \
    X(PAGE_ERASED) X(WRITE_ONE) X(WRITE_TWO) X(WRITE_ONES_KEEPS) X(NEIGHBOURS_KEPT) X(READY_AFTER) \
    X(NO_WEN_KEPT) X(NO_WEN_FAULTS) X(EEN_WRITE_KEPT) X(AGAIN_WITH_WEN) X(HALFWORD_FAULTS) X(HALFWORD_KEPT) \
    X(ERASE_NO_EEN_KEPT) X(ERASE_WEN_KEPT) X(ERASE_OTHER_PAGE_KEPT) X(ERASE_LAST_WORD) \
    X(WRITE_BUSY_SEEN) X(WRITE_US) X(ERASE_BUSY_SEEN) X(ERASE_US) X(ERASE_RAM_DONE) X(CPU_HALTED) \
    X(PARTIAL_US) X(PARTIAL_ONE) X(PARTIAL_ALL) X(PARTIAL_OTHER_KEPT) \
    X(UICR_BLANK) X(UICR_WRITTEN) X(UICR_SECOND_WRITE) X(UICR_NEIGHBOUR) X(UICR_NO_EEN_KEPT) X(UICR_ERASED) X(UICR_ERASE_US) X(UICR_FLASH_KEPT) \
    X(ICACHE_HITS) X(ICACHE_HITS_CLEARED) X(FICR_PAGESIZE) X(FICR_CODESIZE) X(FICR_PART) X(CONFIG_READS_BACK)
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
#define NVMC 0x4001E000u
#define READY      R32(NVMC + 0x400u)
#define CONFIG     R32(NVMC + 0x504u)
#define ERASEPAGE  (NVMC + 0x508u)
#define ERASEUICR  (NVMC + 0x514u)
#define ERASEPART  (NVMC + 0x518u)
#define PARTCFG    R32(NVMC + 0x51Cu)
#define ICACHECNF  R32(NVMC + 0x540u)
#define IHIT       R32(NVMC + 0x548u)
#define CUSTOMER(n) (0x10001080u + 4u * (n))
#define PAGE_A 0x60000u
#define PAGE_B 0x61000u
#define PAGE_C 0x62000u
enum { REN, WEN, EEN };

/* ---- a HardFault handler that counts and goes on ---- */
static volatile uint32_t faults;
__attribute__((used)) static void fault_c(uint32_t *frame)
{
    uint32_t cfsr = R32(0xE000ED28u);
    faults++;
    if (cfsr & (1u << 9)) frame[6] += 2;       /* precise: the store (2 bytes long) is skipped; an imprecise one is already behind */
    R32(0xE000ED28u) = cfsr; R32(0xE000ED2Cu) = R32(0xE000ED2Cu);
}
__attribute__((naked)) static void on_fault(void) { __asm volatile("mrs r0, msp\n b fault_c\n"); }
__attribute__((naked, noinline)) static void store32(uint32_t a __attribute__((unused)), uint32_t v __attribute__((unused)))
{ __asm volatile("str r1, [r0]\n nop\n dsb\n nop\n nop\n bx lr\n"); }
__attribute__((naked, noinline)) static void store16(uint32_t a __attribute__((unused)), uint32_t v __attribute__((unused)))
{ __asm volatile("strh r1, [r0]\n nop\n dsb\n nop\n nop\n bx lr\n"); }
static void mode(uint32_t m) { CONFIG = m; (void)CONFIG; __asm volatile("dsb"); WAIT(READY); }
static void put(uint32_t a, uint32_t v) { mode(WEN); store32(a, v); WAIT(READY); mode(REN); }
static void erase(uint32_t a) { mode(EEN); R32(ERASEPAGE) = a; __asm volatile("dsb"); WAIT(READY); mode(REN); }
static uint32_t all_ones(uint32_t page) { uint32_t x = 0xFFFFFFFFu; for (uint32_t i = 0; i < 0x1000; i += 4) x &= R32(page + i); return x; }

/* Runs from RAM, where the CPU isn't halted: store, then watch READY. out[0] ticks until ready, out[1] READY read 0 at least once, out[2] READY in the end. */
__attribute__((noinline, aligned(4), optimize("no-jump-tables"))) static void watch_(uint32_t a, uint32_t v, volatile uint32_t *out)
{
    uint32_t busy = 0, left = 20000000u;
    R32(CAPTURE(0)) = 1;
    R32(a) = v;
    __asm volatile("dsb");
    while (!READY && --left) busy = 1;
    R32(CAPTURE(1)) = 1;
    out[0] = CC(1) - CC(0); out[1] = busy; out[2] = READY;
}
static uint32_t code[64] __attribute__((aligned(4)));
static volatile uint32_t out[3];
static void watch(uint32_t a, uint32_t v)
{
    void (*f)(uint32_t, uint32_t, volatile uint32_t *) = (void (*)(uint32_t, uint32_t, volatile uint32_t *))((uintptr_t)code | 1u);
    f(a, v, out);
}
__attribute__((noinline, aligned(64))) static uint32_t elsewhere(void) { R32(CAPTURE(1)) = 1; return CC(1); }

int main(void)
{
    uint32_t x;
    W(READY_RESET) = READY; W(CONFIG_RESET) = CONFIG; W(PARTIALCFG_RESET) = PARTCFG; W(ICACHE_RESET) = ICACHECNF;
    W(FICR_PAGESIZE) = R32(0x10000010u); W(FICR_CODESIZE) = R32(0x10000014u); W(FICR_PART) = R32(0x10000100u);
    hfxo_on(); clock_on();
    faults = 0;
    set_vector(3, on_fault);
    { volatile uint32_t *to = code; uint32_t from = (uint32_t)(uintptr_t)watch_ & ~1u; for (uint32_t i = 0; i < 64; i++) to[i] = R32(from + 4u * i); }

    /* ---- erase, and words that can only lose bits ---- */
    erase(PAGE_A); erase(PAGE_B); erase(PAGE_C);
    W(PAGE_ERASED) = all_ones(PAGE_A) & all_ones(PAGE_B);
    put(PAGE_A + 0x10u, 0xFFFF0F0Fu); W(WRITE_ONE) = R32(PAGE_A + 0x10u);
    put(PAGE_A + 0x10u, 0x0F0FFFFFu); W(WRITE_TWO) = R32(PAGE_A + 0x10u);
    put(PAGE_A + 0x20u, 0x12345678u); put(PAGE_A + 0x20u, 0xFFFFFFFFu); W(WRITE_ONES_KEEPS) = R32(PAGE_A + 0x20u);
    W(NEIGHBOURS_KEPT) = R32(PAGE_A + 0x0Cu) & R32(PAGE_A + 0x14u) & R32(PAGE_A + 0x1Cu) & R32(PAGE_A + 0x24u);
    W(READY_AFTER) = READY;
    mode(WEN); x = CONFIG; mode(EEN); x |= CONFIG << 4; mode(REN); x |= CONFIG << 8; W(CONFIG_READS_BACK) = x;

    /* ---- writes that must not happen, then the same word written properly ---- */
    faults = 0; store32(PAGE_A + 0x40u, 0xCAFE0001u); W(NO_WEN_FAULTS) = faults; W(NO_WEN_KEPT) = R32(PAGE_A + 0x40u);
    mode(EEN); store32(PAGE_A + 0x40u, 0xCAFE0002u); WAIT(READY); mode(REN); W(EEN_WRITE_KEPT) = R32(PAGE_A + 0x40u);
    put(PAGE_A + 0x40u, 0xCAFE0003u); W(AGAIN_WITH_WEN) = R32(PAGE_A + 0x40u);
    mode(WEN); faults = 0; store16(PAGE_A + 0x50u, 0x1234u); WAIT(READY); W(HALFWORD_FAULTS) = faults; mode(REN); W(HALFWORD_KEPT) = R32(PAGE_A + 0x50u);

    /* ---- erases that must not happen, and the neighbour of an erased page ---- */
    put(PAGE_B, 0x11112222u); put(PAGE_B + 0xFFCu, 0x33334444u); put(PAGE_C, 0x55556666u);
    store32(ERASEPAGE, PAGE_B); WAIT(READY); W(ERASE_NO_EEN_KEPT) = R32(PAGE_B);
    mode(WEN); store32(ERASEPAGE, PAGE_B); WAIT(READY); mode(REN); W(ERASE_WEN_KEPT) = R32(PAGE_B);
    erase(PAGE_B); W(ERASE_LAST_WORD) = all_ones(PAGE_B); W(ERASE_OTHER_PAGE_KEPT) = R32(PAGE_C);

    /* ---- how long, seen from RAM ---- */
    mode(WEN); watch(PAGE_B + 0x80u, 0x600DF00Du); W(WRITE_US) = in_us(out[0]); W(WRITE_BUSY_SEEN) = out[1]; mode(REN);
    mode(EEN); watch(ERASEPAGE, PAGE_B); W(ERASE_US) = in_us(x = out[0]); W(ERASE_BUSY_SEEN) = out[1]; mode(REN);
    W(ERASE_RAM_DONE) = all_ones(PAGE_B);
    /* and from flash: the next instructions wait for the erase */
    mode(EEN);
    R32(CAPTURE(0)) = 1;
    R32(ERASEPAGE) = PAGE_B;
    __asm volatile("dsb\n nop\n nop\n nop\n nop\n nop\n nop\n nop\n nop");
    { uint32_t t = elsewhere() - CC(0); W(CPU_HALTED) = x > 1600u && t >= x - x / 8u; }
    WAIT(READY); mode(REN);

    /* ---- partial erase: 10 ms a time, 9 times is more than the longest erase (85 ms) ---- */
    for (uint32_t i = 0; i < 0x1000; i += 0x100) put(PAGE_A + i + 0x60u, 0);
    PARTCFG = 10;
    mode(EEN); watch(ERASEPART, PAGE_A); mode(REN); W(PARTIAL_US) = in_us(out[0]); W(PARTIAL_ONE) = R32(PAGE_A + 0x60u);
    for (int i = 0; i < 8; i++) { mode(EEN); watch(ERASEPART, PAGE_A); mode(REN); }
    W(PARTIAL_ALL) = all_ones(PAGE_A); W(PARTIAL_OTHER_KEPT) = R32(PAGE_C);

    /* ---- UICR: CUSTOMER[] ---- */
    mode(EEN); R32(ERASEUICR) = 1; __asm volatile("dsb"); WAIT(READY); mode(REN);
    W(UICR_BLANK) = R32(CUSTOMER(0)) & R32(CUSTOMER(1)) & R32(CUSTOMER(31));
    put(CUSTOMER(0), 0xA5FFF00Fu); W(UICR_WRITTEN) = R32(CUSTOMER(0));
    put(CUSTOMER(0), 0xFF5AFFFFu); W(UICR_SECOND_WRITE) = R32(CUSTOMER(0));
    W(UICR_NEIGHBOUR) = R32(CUSTOMER(1));
    store32(ERASEUICR, 1); WAIT(READY); W(UICR_NO_EEN_KEPT) = R32(CUSTOMER(0));
    mode(EEN); watch(ERASEUICR, 1); mode(REN); W(UICR_ERASE_US) = in_us(out[0]); W(UICR_ERASED) = R32(CUSTOMER(0));
    W(UICR_FLASH_KEPT) = R32(PAGE_C);

    /* ---- instruction cache counters ---- */
    ICACHECNF = 0x101; IHIT = 0;
    for (volatile uint32_t i = 0; i < 200; i++) { }
    W(ICACHE_HITS) = IHIT > 200u;
    ICACHECNF = 1; (void)ICACHECNF; IHIT = 0; W(ICACHE_HITS_CLEARED) = IHIT;
    ICACHECNF = 0;
    done();
    return 0;
}
