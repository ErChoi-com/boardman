/* A room station: an LM75B's temperature and the wanted one on an SSD1306, a heat LED below it, a fan by PWM above it, a buzzer past
 * 40 C. Tenths of a degree throughout. Registers: RM0091; the display's commands: SSD1306 datasheet, section 9. 8 MHz (HSI).
 * PA0 knob, PA2 MENU, PA3 OK, PA6 fan (TIM3_CH1), PA9 serial output, PB0 heat, PB1 buzzer (TIM14_CH1), PB6/PB7 I2C1. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define A 0x48000000u
#define B 0x48000400u
#define I2C 0x40005400u
#define T3 0x40000400u
#define T14 0x40002000u
#define ADC 0x40012400u
#define U1 0x40013800u
static volatile uint32_t ms; void SysTick_Handler(void) { ms++; }
static void mode(uint32_t p, int n, uint32_t m) { R(p) = (R(p) & ~(3u << 2 * n)) | m << 2 * n; }
static void af(uint32_t p, int n, uint32_t f) { uint32_t r = p + 0x20 + (n / 8) * 4; R(r) = (R(r) & ~(15u << 4 * (n & 7))) | f << 4 * (n & 7); mode(p, n, 2); }
static void putc_(char c) { for (int t = 0; t < 20000 && !(R(U1 + 0x1C) & 128); t++) { } R(U1 + 0x28) = (uint8_t)c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static char *dec(char *p, int v) { char b[8]; int n = 0; if (v < 0) { *p++ = '-'; v = -v; } do b[n++] = '0' + v % 10; while (v /= 10); while (n) *p++ = b[--n]; *p = 0; return p; }
static char *tenth(char *p, int v) { if (v < 0) { *p++ = '-'; v = -v; } p = dec(p, v / 10); *p++ = '.'; *p++ = '0' + v % 10; *p = 0; return p; }
static int i2c(uint32_t addr, const uint8_t *w, int nw, uint8_t *r, int nr)
{
    if (nw) {
        R(I2C + 4) = addr << 1 | (uint32_t)nw << 16 | (nr ? 0 : 1u << 25) | 1u << 13;
        for (int i = 0; i < nw; i++) { int t = 50000; while (!(R(I2C + 0x18) & 2) && --t) { } if (!t) return 0; R(I2C + 0x28) = w[i]; }
        int t = 50000; while (!(R(I2C + 0x18) & (nr ? 64 : 32)) && --t) { }
    }
    if (nr) {
        R(I2C + 4) = addr << 1 | 1u << 10 | (uint32_t)nr << 16 | 1u << 25 | 1u << 13;
        for (int i = 0; i < nr; i++) { int t = 50000; while (!(R(I2C + 0x18) & 4) && --t) { } if (!t) return 0; r[i] = (uint8_t)R(I2C + 0x24); }
    }
    R(I2C + 0x1C) = 0x3F38; return 1;
}
static const char GLYPHS[] = " 0123456789.-:%CADEFHLMNOPRSTU";
static const uint8_t FONT[][5] = {{0,0,0,0,0},{62,81,73,69,62},{0,66,127,64,0},{66,97,81,73,70},{33,65,69,75,49},{24,20,18,127,16},{39,69,69,69,57},{60,74,73,73,48},{1,113,9,5,3},{54,73,73,73,54},{6,73,73,41,30},{0,96,96,0,0},{8,8,8,8,8},{0,54,54,0,0},{35,19,8,100,98},{62,65,65,65,34},{126,17,17,17,126},{127,65,65,34,28},{127,73,73,73,65},{127,9,9,9,1},{127,8,8,8,127},{127,64,64,64,64},{127,2,12,2,127},{127,4,8,16,127},{62,65,65,65,62},{127,9,9,9,6},{127,9,25,41,70},{70,73,73,73,49},{1,1,127,1,1},{63,64,64,64,63}};
static uint8_t fb[1024];
static void dot(int x, int y) { if (x >= 0 && x < 128 && y >= 0 && y < 64) fb[x + y / 8 * 128] |= 1u << (y & 7); }
static void text(int x, int y, int k, const char *s)
{
    for (; *s; s++, x += 6 * k) { int g = 0; while (GLYPHS[g] && GLYPHS[g] != *s) g++;
        if (!GLYPHS[g]) continue;
        for (int c = 0; c < 5; c++) for (int r = 0; r < 7; r++) if (FONT[g][c] >> r & 1) for (int i = 0; i < k * k; i++) dot(x + c * k + i % k, y + r * k + i / k); }
}
static void cmd(uint8_t c) { uint8_t b[2] = {0, c}; i2c(0x3C, b, 2, 0, 0); }
static void show(void)
{
    static const uint8_t home[] = {0x21, 0, 127, 0x22, 0, 7};
    for (unsigned i = 0; i < sizeof home; i++) cmd(home[i]);
    for (int i = 0; i < 1024; i += 32) { uint8_t b[33]; b[0] = 0x40; for (int j = 0; j < 32; j++) b[j + 1] = fb[i + j]; i2c(0x3C, b, 33, 0, 0); }
}
int main(void)
{
    R(0x40021014) |= 3u << 17; R(0x40021018) |= 1u << 14 | 1u << 9; R(0x4002101C) |= 1u << 21 | 1u << 1 | 1u << 8;
    mode(A, 0, 3); mode(A, 2, 0); mode(A, 3, 0); R(A + 0xC) |= 1u << 4 | 1u << 6; mode(B, 0, 1);
    af(A, 6, 1); af(A, 9, 1); af(A, 10, 1); af(B, 1, 0); R(B + 4) |= 3u << 6; af(B, 6, 1); af(B, 7, 1);
    R(U1 + 0xC) = 8000000 / 115200; R(U1) = 13;
    R(I2C + 0x10) = 0x2000090E; R(I2C) = 1;
    R(T3 + 0x28) = 0; R(T3 + 0x2C) = 399; R(T3 + 0x18) = 0x68; R(T3 + 0x20) = 1; R(T3 + 0x34) = 0; R(T3 + 0x14) = 1; R(T3) = 1;
    R(T14 + 0x28) = 7; R(T14 + 0x2C) = 499; R(T14 + 0x18) = 0x68; R(T14 + 0x20) = 1; R(T14 + 0x34) = 0; R(T14 + 0x14) = 1; R(T14) = 1;
    R(ADC + 8) |= 1; for (int t = 0; t < 1000 && !(R(ADC) & 1); t++) { } R(ADC + 0x28) = 1;
    R(0xE000E014) = 7999; R(0xE000E018) = 0; R(0xE000E010) = 7;
    static const uint8_t init[] = {0xAE, 0xD5, 0x80, 0xA8, 63, 0xD3, 0, 0x40, 0x8D, 0x14, 0x20, 0, 0xA1, 0xC8, 0xDA, 0x12, 0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF};
    for (unsigned i = 0; i < sizeof init; i++) cmd(init[i]);
    puts_("room station\r\n");
    int page = 0, muted = 0, was = 0; uint32_t next = 0, tell = 0; int hist[128] = {0};
    for (;;) {
        while ((int32_t)(ms - next) < 0) { } next += 100;
        int down = ~R(A + 0x10) >> 2 & 3, hit = down & ~was; was = down;
        if (hit & 1) page ^= 1;
        if (hit & 2) muted ^= 1;
        R(ADC + 8) |= 4; for (int t = 0; t < 5000 && !(R(ADC) & 4); t++) { }
        int set = 100 + (int)(R(ADC + 0x40) & 0xFFF) * 250 / 4095;           /* tenths of a degree, 10 to 35 */
        uint8_t reg = 0, raw[2] = {0, 0}; i2c(0x48, &reg, 1, raw, 2);
        int temp = ((int16_t)(raw[0] << 8 | raw[1]) >> 5) * 10 / 8;
        int fan = temp > set ? (temp - set) * 2 : 0; if (fan > 100) fan = 100;
        int heat = temp < set - 5, alarm = temp > 400 && !muted;
        R(B + 0x18) = heat ? 1u : 1u << 16; R(T3 + 0x34) = (uint32_t)fan * 4; R(T14 + 0x34) = alarm ? 250 : 0;
        for (int i = 0; i < 127; i++) hist[i] = hist[i + 1];
        hist[127] = temp;
        for (int i = 0; i < 1024; i++) fb[i] = 0;
        char s[24], *p;
        if (!page) {
            text(0, 0, 1, "ROOM"); if (heat) text(104, 0, 1, "HEAT"); if (alarm) text(56, 0, 1, "HOT");
            p = tenth(s, temp); *p++ = 'C'; *p = 0; text(4, 16, 4, s);
            text(0, 56, 1, "SET"); tenth(s, set); text(24, 56, 1, s); text(72, 56, 1, "FAN"); p = dec(s, fan); *p++ = '%'; *p = 0; text(96, 56, 1, s);
        } else {
            text(0, 0, 1, "TEMP"); tenth(s, temp); text(30, 0, 1, s);
            for (int x = 0; x < 128; x++) { int y = 63 - hist[x] / 12; if (y < 10) y = 10; if (y > 63) y = 63; dot(x, y); dot(x, 63); }
        }
        show();
        if ((int32_t)(ms - tell) >= 0) { tell = ms + 200;
            puts_("temp="); tenth(s, temp); puts_(s); puts_(" C set="); tenth(s, set); puts_(s); puts_(" C fan="); dec(s, fan); puts_(s); puts_("% heat="); putc_('0' + heat); puts_("\r\n"); }
    }
}
