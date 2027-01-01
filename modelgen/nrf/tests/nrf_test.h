/* Start-up, result words and waits for the register-level tests (CONTRACT.md). No library is needed. */
#ifndef NRF_TEST_H
#define NRF_TEST_H
#include <stdint.h>
#define R32(a) (*(volatile uint32_t *)(a))
#define RESULTS ((volatile uint32_t *)0x20000400u)     /* word 0 DONE, word 1 TIMEOUTS, then WORDS in order */
#define DONE_MAGIC 0x52F0D0D0u
#ifndef WAIT_LOOPS
#define WAIT_LOOPS 3000000u
#endif
extern uint32_t __stack_top;
int main(void);
enum { W_DONE, W_TIMEOUTS,
#define X(n) W_##n,
WORDS(X)
#undef X
W_COUNT };
#define W(n) RESULTS[W_##n]
#define WAIT(c) do { uint32_t t_ = WAIT_LOOPS; while (!(c) && --t_) { } if (!t_) RESULTS[W_TIMEOUTS]++; } while (0)
static inline void done(void) { RESULTS[W_DONE] = DONE_MAGIC; __asm volatile("dsb"); }
static inline void irq_on(int n) { R32(0xE000E100u + 4u * ((uint32_t)n / 32u)) = 1u << (n % 32); }
static inline void irq_off(int n) { R32(0xE000E180u + 4u * ((uint32_t)n / 32u)) = 1u << (n % 32); }
static inline uint32_t irq_pending(int n) { return (R32(0xE000E200u + 4u * ((uint32_t)n / 32u)) >> (n % 32)) & 1u; }
static inline void irq_unpend(int n) { R32(0xE000E280u + 4u * ((uint32_t)n / 32u)) = 1u << (n % 32); }
static inline void irqs_allowed(void) { __asm volatile("cpsie i"); }
__attribute__((noreturn, used)) static void reset_(void)
{
    for (volatile uint32_t *p = RESULTS; p < RESULTS + W_COUNT; p++) *p = 0;
    main();
    for (;;) __asm volatile("wfe");
}
__attribute__((used)) static void stray_(void) { for (;;) { } }
#define H(n) __attribute__((weak, alias("stray_"))) void IRQ##n##_Handler(void);
#define ALL(F) F(0) F(1) F(2) F(3) F(4) F(5) F(6) F(7) F(8) F(9) F(10) F(11) F(12) F(13) F(14) F(15) F(16) F(17) F(18) F(19) F(20) F(21) F(22) F(23) \
    F(24) F(25) F(26) F(27) F(28) F(29) F(30) F(31) F(32) F(33) F(34) F(35) F(36) F(37) F(38) F(39) F(40) F(41) F(42) F(43) F(44) F(45) F(46) F(47)
ALL(H)
#undef H
#define V(n) IRQ##n##_Handler,
__attribute__((section(".vectors"), used)) static void (*const vectors_[16 + 48])(void) = {
    (void (*)(void))&__stack_top, reset_, stray_, stray_, stray_, stray_, stray_, 0, 0, 0, 0, stray_, stray_, 0, stray_, stray_, ALL(V)
};
#undef V
#endif
