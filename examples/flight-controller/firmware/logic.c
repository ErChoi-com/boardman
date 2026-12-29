#include "logic.h"

/* SBUS: 25 bytes, 0x0F first, sixteen 11-bit channels least bit first, a flag byte, 0x00 last (SBUS2: a low half of 4).
 * Sticks in the middle put 0x0F inside a frame as well, so a frame starts after a pause on the line and nowhere else, and one
 * with a damaged byte in it is left out to its end. */
bool sbus_byte(sbus_t *s, uint8_t b, bool rested, bool bad, rc_t *out)
{
    if (rested) s->n = 0, s->skip = false;
    if (bad || (s->n == 0 && b != 0x0F)) s->skip = true;
    if (s->skip) return false;
    s->buf[s->n++] = b;
    if (s->n < 25) return false;
    s->n = 0;
    s->skip = true;
    if (b != 0x00 && (b & 0x0F) != 0x04) return false;
    for (unsigned c = 0; c < 16; c++) {
        uint32_t v = 0;
        for (unsigned k = 0; k < 11; k++) {
            unsigned bit = c * 11 + k;
            if (s->buf[1 + bit / 8] >> (bit % 8) & 1) v |= 1u << k;
        }
        out->ch[c] = (uint16_t)v;
    }
    out->lost = s->buf[23] >> 2 & 1;
    out->failsafe = s->buf[23] >> 3 & 1;
    return true;
}

/* map: for the board's x (nose), y (left) and z (up), which sensor axis (1..3) and its sign. */
void imu_axes(const int16_t raw[3], const int8_t map[3], float scale, float out[3])
{
    for (int k = 0; k < 3; k++) {
        int a = map[k] < 0 ? -map[k] : map[k];
        out[k] = (map[k] < 0 ? -scale : scale) * (float)raw[a - 1];
    }
}

static float clamp(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }
static float stick(uint16_t raw) { return clamp(((float)raw - 992.0f) / 820.0f, -1.0f, 1.0f); }     /* 172..992..1811 */

/* Rate control of a quad X. Motors: 1 rear right, 2 front right, 3 rear left, 4 front left (1 and 4 turn clockwise, 2 and 3 the other way). */
void control(ctl_t *c, const rc_t *rc, bool rc_ok, const float gyro_dps[3], float dt, uint16_t pulse[4])
{
    static const float KP[3] = {0.9f, 0.9f, 2.0f}, KI[3] = {1.2f, 1.2f, 1.5f}, KD[3] = {0.006f, 0.006f, 0.0f}, FULL[3] = {600.0f, 600.0f, 400.0f};
    static const int8_t MIX[4][3] = {{-1, 1, 1}, {-1, -1, -1}, {1, 1, -1}, {1, -1, 1}};         /* roll, pitch, yaw */
    float throttle = (stick(rc->ch[2]) + 1.0f) * 0.5f, want[3], out[3];
    bool ask = rc_ok && !rc->failsafe && rc->ch[4] > 1400;
    if (!rc_ok || rc->failsafe) c->seen_off = false;            /* after a silence the pilot switches off and on again */
    else if (!ask) c->seen_off = true;
    if (!ask) c->armed = false;
    else if (!c->armed) c->seen_off = c->armed = c->seen_off && throttle < 0.03f;     /* only as the switch goes on, with the throttle down */
    if (!c->armed) {
        for (int k = 0; k < 3; k++) c->i[k] = 0, c->last[k] = gyro_dps[k];
        for (int m = 0; m < 4; m++) pulse[m] = PULSE_OFF;
        return;
    }
    want[0] = stick(rc->ch[0]) * FULL[0];
    want[1] = stick(rc->ch[1]) * FULL[1];
    want[2] = -stick(rc->ch[3]) * FULL[2];
    for (int k = 0; k < 3; k++) {
        float err = want[k] - gyro_dps[k];
        c->i[k] = throttle < 0.03f ? 0.0f : clamp(c->i[k] + err * KI[k] * dt, -150.0f, 150.0f);
        out[k] = clamp(err * KP[k] + c->i[k] - (gyro_dps[k] - c->last[k]) / dt * KD[k], -400.0f, 400.0f);
        c->last[k] = gyro_dps[k];
    }
    float base = (float)PULSE_IDLE + throttle * 800.0f, v[4], top = 0.0f;
    for (int m = 0; m < 4; m++) {
        v[m] = base + MIX[m][0] * out[0] + MIX[m][1] * out[1] + MIX[m][2] * out[2];
        if (v[m] > top) top = v[m];
    }
    for (int m = 0; m < 4; m++)     /* one motor at its limit: the others give way, so the turning force is kept */
        pulse[m] = (uint16_t)clamp(top > PULSE_MAX ? v[m] - (top - PULSE_MAX) : v[m], PULSE_IDLE, PULSE_MAX);
}

/* A sag, or a reading that failed (0), is no reason to take the pilot's picture away: off after two seconds low, never in flight. */
bool bec10(bec_t *b, uint32_t vbat_mv, bool armed)
{
    if (vbat_mv == 0) return b->on;
    if (vbat_mv > 13200u) b->on = true;
    b->low = b->on && !armed && vbat_mv < 12800u ? b->low + 1 : 0;
    if (b->low >= 20) b->on = false, b->low = 0;
    return b->on;
}
