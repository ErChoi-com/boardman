/* ECB (PS 6.7): AES-128 against published vectors, the data structure, time, starting while busy, stopping, interrupts. */
#define WORDS(X) \
    X(RESET_REGS) X(PTR_RD) X(FIPS_OK) X(FIPS_WORD) X(SP800_OK) X(ZERO_OK) X(INPUT_KEPT) X(AROUND_KEPT) X(OTHER_BLOCK) X(CHAIN_OK) X(TIME_TICKS) \
    X(NOT_BEFORE_START) X(NO_ERROR) X(BUSY_ERROR) X(BUSY_FIRST) X(STOP_ERROR) X(STOP_NO_END) X(STOP_IDLE_ERROR) X(AFTER_STOP_OK) X(IRQ_END) \
    X(IRQ_ERROR) X(MASK_RD) X(EVENT_CLEARS) X(PPI_START)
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
#define ECB      0x4000E000u
#define EGU0     0x40014000u
#define STARTECB (ECB + 0x000)
#define STOPECB  (ECB + 0x004)
#define ENDECB   (ECB + 0x100)
#define ERRORECB (ECB + 0x104)
#define PTR      R32(ECB + 0x504)

static const uint8_t KEY1[16] = { 0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F };
static const uint8_t TXT1[16] = { 0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x99, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF };
static const uint8_t OUT1[16] = { 0x69, 0xC4, 0xE0, 0xD8, 0x6A, 0x7B, 0x04, 0x30, 0xD8, 0xCD, 0xB7, 0x80, 0x70, 0xB4, 0xC5, 0x5A };
static const uint8_t KEY2[16] = { 0x2B, 0x7E, 0x15, 0x16, 0x28, 0xAE, 0xD2, 0xA6, 0xAB, 0xF7, 0x15, 0x88, 0x09, 0xCF, 0x4F, 0x3C };
static const uint8_t TXT2[16] = { 0x6B, 0xC1, 0xBE, 0xE2, 0x2E, 0x40, 0x9F, 0x96, 0xE9, 0x3D, 0x7E, 0x11, 0x73, 0x93, 0x17, 0x2A };
static const uint8_t OUT2[16] = { 0x3A, 0xD7, 0x7B, 0xB4, 0x0D, 0x7A, 0x36, 0x60, 0xA8, 0x9E, 0xCA, 0xF3, 0x24, 0x66, 0xEF, 0x97 };
static const uint8_t ZERO[16] = { 0 };
static const uint8_t OUT0[16] = { 0x66, 0xE9, 0x4B, 0xD4, 0xEF, 0x8A, 0x2C, 0x3B, 0x88, 0x4C, 0xFA, 0x59, 0xCA, 0x34, 0x2B, 0x2E };
static const uint8_t TEN[16]  = { 0xC5, 0x8B, 0xA5, 0xF9, 0xB1, 0x83, 0x7A, 0xC9, 0x6E, 0x57, 0xAE, 0xE3, 0x7E, 0x9C, 0xE0, 0x6D };

/* 16 guard bytes, key, text, result, 16 guard bytes */
static volatile uint8_t ram1[80] __attribute__((aligned(4))), ram2[80] __attribute__((aligned(4)));
static void put(volatile uint8_t *d, const uint8_t *s) { for (int i = 0; i < 16; i++) d[i] = s[i]; }
static uint32_t same(const volatile uint8_t *d, const uint8_t *s) { uint32_t ok = 1; for (int i = 0; i < 16; i++) if (d[i] != s[i]) ok = 0; return ok; }
static uint32_t filled(const volatile uint8_t *d, uint8_t v) { uint32_t ok = 1; for (int i = 0; i < 16; i++) if (d[i] != v) ok = 0; return ok; }
static void load(volatile uint8_t *ram, const uint8_t *key, const uint8_t *txt)
{ for (int i = 0; i < 80; i++) ram[i] = 0xA5; put(ram + 16, key); put(ram + 32, txt); PTR = (uint32_t)(ram + 16); clr(ENDECB); clr(ERRORECB); }
static void run(void) { clr(ENDECB); GO(STARTECB); WAIT(ev(ENDECB)); }

int main(void)
{
    uint32_t a, b;
    W(RESET_REGS) = ev(ENDECB) | ev(ERRORECB) | R32(ECB + 0x304) | PTR;
    watch_on(); counter_on(); xtal_on();

    load(ram1, KEY1, TXT1); W(PTR_RD) = PTR == (uint32_t)(ram1 + 16);
    us(50); W(NOT_BEFORE_START) = ev(ENDECB) | ev(ERRORECB) | !filled(ram1 + 48, 0xA5);
    run(); W(FIPS_OK) = same(ram1 + 48, OUT1); W(FIPS_WORD) = R32(ram1 + 48); W(NO_ERROR) = ev(ERRORECB);
    W(INPUT_KEPT) = same(ram1 + 16, KEY1) && same(ram1 + 32, TXT1); W(AROUND_KEPT) = filled(ram1, 0xA5) && filled(ram1 + 64, 0xA5);
    load(ram2, KEY2, TXT2); run(); W(SP800_OK) = same(ram2 + 48, OUT2); W(OTHER_BLOCK) = same(ram2 + 48, OUT2) && same(ram1 + 48, OUT1);
    load(ram2, ZERO, ZERO); run(); W(ZERO_OK) = same(ram2 + 48, OUT0);
    load(ram1, KEY1, TXT1);
    for (a = 0; a < 10; a++) { run(); for (int i = 0; i < 16; i++) ram1[32 + i] = ram1[48 + i]; }
    W(CHAIN_OK) = same(ram1 + 48, TEN);

    load(ram1, KEY1, TXT1); wire(0, EGU0 + 0x100, STARTECB); wire2(0, CAP(0)); wire(1, ENDECB, CAP(1)); wire2(1, EVCOUNT);
    GO(EGU0); us(50); W(TIME_TICKS) = CAPV(1) - CAPV(0); W(PPI_START) = counted() == 1 && same(ram1 + 48, OUT1); unwire();

    /* a second start, and a stop, while the block is at work: two stores, one after the other */
    load(ram1, KEY1, TXT1); GO(STARTECB); GO(STARTECB); us(50); W(BUSY_ERROR) = ev(ERRORECB); W(BUSY_FIRST) = ev(ENDECB);
    load(ram1, KEY1, TXT1); GO(STARTECB); GO(STOPECB); us(50); W(STOP_ERROR) = ev(ERRORECB); W(STOP_NO_END) = ev(ENDECB);
    load(ram1, KEY1, TXT1); run(); b = same(ram1 + 48, OUT1);
    load(ram1, KEY2, TXT2); GO(STOPECB); us(50); W(STOP_IDLE_ERROR) = ev(ERRORECB); run(); W(AFTER_STOP_OK) = b && same(ram1 + 48, OUT2);

    /* interrupt 14: pending bit, no handler */
    load(ram1, KEY1, TXT1); irq_unpend(14); R32(ECB + 0x304) = 2; run(); us(5); a = irq_pending(14);
    R32(ECB + 0x308) = 2; R32(ECB + 0x304) = 1; us(1); W(IRQ_END) = !a && irq_pending(14); clr(ENDECB); irq_unpend(14);
    load(ram1, KEY1, TXT1); GO(STARTECB); GO(STOPECB); us(50); clr(ENDECB); irq_unpend(14); us(1); a = irq_pending(14);
    R32(ECB + 0x304) = 2; us(1); W(IRQ_ERROR) = !a && irq_pending(14); W(MASK_RD) = R32(ECB + 0x304); R32(ECB + 0x308) = 3;
    run(); clr(ENDECB); clr(ERRORECB); W(EVENT_CLEARS) = ev(ENDECB) | ev(ERRORECB);
    done();
    return 0;
}
