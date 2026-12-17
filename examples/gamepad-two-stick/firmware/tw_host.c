/* tracewright's host hook: the same setup and 1 ms step the chip runs, against mocked registers.
   Built only for the PC (-DTW_HOST); see property_tests in tracewright. */
#include "regs.h"
#include "board.h"
#include "hal.h"
#include "logic.h"

static app_t app;

void tw_setup(void) { hal_setup(); }

/* adc[ch]: 12-bit reading of ADC channel ch; button pins are read from the mocked GPIO_IDR */
int tw_tick(const uint16_t adc[32], uint8_t report[64])
{
    const uint16_t ax[NAXES] = { adc[STICK_X_CH], adc[STICK_Y_CH], adc[STICK2_X_CH], adc[STICK2_Y_CH] };
    rumble_set(app_step(&app, hal_buttons(), ax, report));
    return HID_REPORT_LEN;
}

void tw_reset(void) { app_t z = { 0 }; app = z; }

/* an output report from the host (usb.c: byte 0 = rumble level) */
void tw_output(const uint8_t *rep, int n) { if (n >= 1) app.host_level = rep[0]; }
