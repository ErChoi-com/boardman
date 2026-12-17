#include "logic.h"

uint16_t debounce_step(debounce_t *d, uint16_t raw)
{
    for (int i = 0; i < NBTN; i++) {
        if (((raw >> i) & 1u) != ((d->stable >> i) & 1u)) {
            if (++d->cnt[i] >= DEBOUNCE_SAMPLES) { d->stable ^= (uint16_t)(1u << i); d->cnt[i] = 0; }
        } else {
            d->cnt[i] = 0;
        }
    }
    return d->stable;
}

uint8_t hat_from_dpad(int up, int down, int left, int right)
{
    int dy = (up ? 1 : 0) - (down ? 1 : 0), dx = (right ? 1 : 0) - (left ? 1 : 0);
    static const uint8_t hat[3][3] = { { 5, 4, 3 }, { 6, HAT_NULL, 2 }, { 7, 0, 1 } };  /* [dy+1][dx+1] */
    return hat[dy + 1][dx + 1];
}

uint8_t axis_to8(uint16_t v12, int invert)
{
    uint8_t v = (uint8_t)((v12 > 0xFFFu ? 0xFFFu : v12) >> 4);
    return invert ? (uint8_t)(255u - v) : v;
}

uint8_t rumble_level(uint16_t stable, uint8_t host_level)
{
    return (((stable >> B_START) & 1u) && ((stable >> B_SELECT) & 1u)) ? 255u : host_level;
}

uint32_t rumble_pct(uint8_t level) { return (uint32_t)level * RUMBLE_MAX_PCT / 255u; }

void report_build(uint16_t stable, const uint16_t adc[NAXES], uint8_t rep[HID_REPORT_LEN])
{
    uint16_t bits = stable & 0x3FFu;     /* A B X Y L R SELECT START STICK STICK2 */
    rep[0] = (uint8_t)bits;
    rep[1] = (uint8_t)(bits >> 8);
    rep[2] = hat_from_dpad((stable >> B_UP) & 1u, (stable >> B_DOWN) & 1u, (stable >> B_LEFT) & 1u,
                           (stable >> B_RIGHT) & 1u);
    rep[3] = axis_to8(adc[AX_X], 0);
    rep[4] = axis_to8(adc[AX_Y], 1);     /* HID Y grows downward */
    rep[5] = axis_to8(adc[AX_RX], 0);
    rep[6] = axis_to8(adc[AX_RY], 1);
}

uint8_t app_step(app_t *app, uint16_t raw, const uint16_t adc[NAXES], uint8_t rep[HID_REPORT_LEN])
{
    uint16_t stable = debounce_step(&app->deb, raw);
    report_build(stable, adc, rep);
    return rumble_level(stable, app->host_level);
}
