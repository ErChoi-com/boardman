/* What the RP2040's boot ROM is called for, through the unmodified Pico SDK: float and double arithmetic, conversions,
 * bit and memory functions, the flash's unique ID, a software reset. tests/test_fwsim_rp2040.py works the answers out. */
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "hardware/watchdog.h"
#include "pico/bootrom.h"
#include "pico/double.h"
#include "pico/float.h"
#include "pico/stdlib.h"
#include "pico/unique_id.h"

static uint32_t f2u(float f) { uint32_t u; memcpy(&u, &f, 4); return u; }
static uint64_t d2u(double d) { uint64_t u; memcpy(&u, &d, 8); return u; }
static void pf(const char *n, float f) { printf("%s %08lx\n", n, (unsigned long)f2u(f)); }
static void pd(const char *n, double d) { uint64_t u = d2u(d); printf("%s %08lx%08lx\n", n, (unsigned long)(u >> 32), (unsigned long)u); }
static const float F[] = {1.0f, 3.0f, -2.75f, 0.1f, 1e10f, -7.3e-12f, 16777217.0f, 123.456f};
static const double D[] = {1.0, 3.0, -2.75, 0.1, 1e100, -7.3e-120, 9007199254740993.0, 123.456};
static volatile int __uninitialized_ram(again);     /* volatile: nothing after the last store reads it */

int main(void) {
    stdio_init_all();
    if (again == 0x1234567) { again = 0; printf("again\n"); for (;;) tight_loop_contents(); }
    for (int i = 0; i < 8; i++) for (int k = 0; k < 8; k++) {
        volatile float a = F[i], b = F[k];
        volatile double c = D[i], d = D[k];
        printf("%d%d", i, k); pf("fadd", a + b); printf("%d%d", i, k); pf("fsub", a - b);
        printf("%d%d", i, k); pf("fmul", a * b); printf("%d%d", i, k); pf("fdiv", a / b);
        printf("%d%d", i, k); pd("dadd", c + d); printf("%d%d", i, k); pd("dsub", c - d);
        printf("%d%d", i, k); pd("dmul", c * d); printf("%d%d", i, k); pd("ddiv", c / d);
        printf("%d%dcmp %d %d\n", i, k, (a < b) | (a <= b) << 1 | (a == b) << 2, (c < d) | (c <= d) << 1 | (c == d) << 2);
    }
    volatile int32_t n = -1234567891; volatile uint32_t u = 4000000001u;
    volatile int64_t l = -1234567890123456789ll; volatile uint64_t q = 0xfedcba9876543211ull;
    volatile float x = -1234.75f, y = 0.7f; volatile double w = -98765.4321, z = 0.7;
    pf("i2f", (float)n); pf("u2f", (float)u); pf("l2f", (float)l); pf("q2f", (float)q);
    pd("i2d", (double)n); pd("u2d", (double)u); pd("l2d", (double)l); pd("q2d", (double)q);
    printf("f2i %ld %lu %lld %llu\n", (long)(int32_t)x, (unsigned long)(uint32_t)-x, (long long)x, (unsigned long long)-x);
    printf("d2i %ld %lu %lld %llu\n", (long)(int32_t)w, (unsigned long)(uint32_t)-w, (long long)(w * 1e6), (unsigned long long)(-w * 1e6));
    printf("floor %ld %ld\n", (long)float2int(x), (long)double2int(w));
    printf("fix %ld %ld %ld\n", (long)float2fix(x, 4), (long)double2fix(w, 8), (long)float2int(1e20f));
    volatile float tiny = 1e-39f, big = 1.5e19f, neg = -4.0f;
    printf("edge %llu %d\n", (unsigned long long)float2ufix64(big, 0), sqrtf(neg) < -1e38f); pf("tiny", tiny * 1e10f);
    pf("fix2f", fix2float(-12345, 6)); pd("fix2d", fix2double(-12345, 6));
    pd("f2d", (double)y); pf("d2f", (float)z);
    pf("~fsqrt", sqrtf(y)); pf("~fsin", sinf(y)); pf("~fcos", cosf(y)); pf("~ftan", tanf(y)); pf("~fexp", expf(y)); pf("~fln", logf(y));
    pf("~fatan2", atan2f(y, -1.0f));
    pd("~dsqrt", sqrt(z)); pd("~dsin", sin(z)); pd("~dcos", cos(z)); pd("~dtan", tan(z)); pd("~dexp", exp(z)); pd("~dln", log(z));
    pd("~datan2", atan2(z, -1.0));
    float s, c; sincosf(y, &s, &c); pf("~fsin", s); pf("~fcos", c);
    double s2, c2; sincos(z, &s2, &c2); pd("~dsin", s2); pd("~dcos", c2);
    volatile uint32_t b = 0x00f01200u;
    printf("bits %d %d %d %08lx\n", __builtin_clz(b), __builtin_ctz(b), __builtin_popcount(b), (unsigned long)__rev(b));
    static uint8_t m[64], t[64];
    memset(m, 0xa5, 33); for (int i = 0; i < 64; i++) t[i] = (uint8_t)i;
    memcpy(m + 3, t + 1, 21);
    uint32_t sum = 0; for (int i = 0; i < 64; i++) sum = sum * 31 + m[i];
    printf("mem %08lx\n", (unsigned long)sum);
    char id[2 * PICO_UNIQUE_BOARD_ID_SIZE_BYTES + 1];
    pico_get_unique_board_id_string(id, sizeof id);
    printf("id %s rom %d\ndone\n", id, rp2040_rom_version());
    uart_default_tx_wait_blocking();
    again = 0x1234567;
    *(volatile uint32_t *)0xe000ed0c = 0x05fa0004;      /* SCB AIRCR, SYSRESETREQ */
    for (;;) tight_loop_contents();
}
