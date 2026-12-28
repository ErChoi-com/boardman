/* logic.c on a PC:  cc -o /tmp/logic_test logic_test.c logic.c -lm && /tmp/logic_test */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "logic.h"

static void frame(uint8_t f[25], const uint16_t ch[16], uint8_t flags)
{
    memset(f, 0, 25);
    f[0] = 0x0F;
    for (int bit = 0; bit < 176; bit++) if (ch[bit / 11] >> (bit % 11) & 1) f[1 + bit / 8] |= (uint8_t)(1u << bit % 8);
    f[23] = flags;
}
/* Sends frames with a pause before each, from byte `from` of the first one, leaving byte `lost` out; returns the frames taken. */
static int send(sbus_t *s, const uint8_t f[25], int frames, int from, int lost, rc_t *rc)
{
    int got = 0;
    for (int n = 0; n < frames; n++)
        for (int k = n ? 0 : from; k < 25; k++)
            if (n || k != lost) got += sbus_byte(s, f[k], n > 0 && k == 0, false, rc);
    return got;
}

int main(void)
{
    static const uint16_t VALUES[] = {0, 172, 992, 1000, 1024, 1811, 2047};
    uint8_t f[25];
    rc_t rc;
    for (unsigned v = 0; v < sizeof VALUES / sizeof *VALUES; v++) {     /* 992 puts 0x0F inside the frame, twice */
        uint16_t ch[16];
        for (int c = 0; c < 16; c++) ch[c] = VALUES[v];
        frame(f, ch, 0);
        for (int from = 1; from < 25; from++) {         /* switched on in the middle of a frame: every one after it is taken */
            sbus_t s = {0};
            assert(send(&s, f, 5, from, -1, &rc) == 4 && rc.ch[15] == VALUES[v]);
        }
        for (int lost = 0; lost < 25; lost++) {
            sbus_t s = {0};
            assert(send(&s, f, 5, 0, lost, &rc) == 4);
        }
        sbus_t s = {0};
        for (int k = 0; k < 25; k++) assert(!sbus_byte(&s, f[k], k == 0, k == 7, &rc));     /* a byte with a bad parity bit */
    }

    ctl_t c = {0};
    uint16_t p[4];
    float still[3] = {0, 0, 0}, turning[3] = {100, 0, 0};
    rc_t up = {.ch = {992, 992, 172, 992, 1811}}, off = {.ch = {992, 992, 172, 992, 172}}, half = {.ch = {992, 992, 992, 992, 1811}};
    control(&c, &up, true, still, 0.001f, p);
    assert(!c.armed && p[0] == PULSE_OFF);              /* the switch is on already at power-up */
    control(&c, &off, true, still, 0.001f, p);
    control(&c, &half, true, still, 0.001f, p);
    assert(!c.armed);                                   /* throttle not down */
    control(&c, &up, true, still, 0.001f, p);
    assert(!c.armed);                                   /* and lowering it afterwards doesn't start the motors */
    control(&c, &off, true, still, 0.001f, p);
    control(&c, &up, true, still, 0.001f, p);
    assert(c.armed && p[0] == PULSE_IDLE);
    control(&c, &half, true, still, 0.001f, p);
    assert(p[0] == p[1] && p[1] == p[2] && p[2] == p[3] && p[0] > 1400 && p[0] < 1600);
    control(&c, &half, true, turning, 0.001f, p);
    assert(p[0] > p[2] && p[1] > p[3]);                 /* the right side goes down: the right motors push it up again */
    control(&c, &half, false, still, 0.001f, p);
    assert(!c.armed && p[0] == PULSE_OFF);
    control(&c, &up, true, still, 0.001f, p);
    assert(!c.armed);                                   /* back after a silence: off and on again first */

    bec_t b = {0};
    assert(!bec10(&b, 12900, false) && bec10(&b, 13300, false) && bec10(&b, 0, false));
    for (int k = 0; k < 100; k++) assert(bec10(&b, 12000, true));
    for (int k = 0; k < 19; k++) assert(bec10(&b, 12000, false));
    assert(!bec10(&b, 12000, false) && !bec10(&b, 0, false));
    puts("logic: all as wanted");
    return 0;
}
