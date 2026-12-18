/* DIY gamepad firmware for STM32F072C8T6 (bare metal).
   - 13 buttons on their schematic pins (internal pull-ups, 5 ms debounce)
   - analog sticks: left on ADC_IN0 (X, PA0) / ADC_IN1 (Y, PA1), right on ADC_IN8 (PB0) / ADC_IN9 (PB1)
   - USB HID gamepad report (buttons, hat = D-pad, X, Y, Rx, Ry); output report = rumble level
   - rumble: TIM3_CH1 PWM on PA6, 20 kHz, duty capped at 60 % (3 V coin motor on 5 V)
   - debug: every report change (and a 500 ms heartbeat) printed on USART1 TX (PA9), 115200 8N1
   - status LED on PB8: on while any button is held, slow blink while USB is not configured */
#include "regs.h"
#include "board.h"
#include "usb.h"
#include "logic.h"
#include "hal.h"

static volatile uint32_t ms_ticks;
void SysTick_Handler(void) { ms_ticks++; }

int main(void)
{
    hal_setup();
    SYST_RVR = SYSCLK_HZ / 1000u - 1u;
    SYST_CVR = 0;
    SYST_CSR = 7u;                           /* processor clock, interrupt, enable */
    usb_init();

    uart_puts("\r\nGAMEPAD fw 0.1 STM32F072 boot\r\n");

    app_t app = { 0 };
    uint16_t adc[NAXES];
    uint8_t rep[HID_REPORT_LEN], prev[HID_REPORT_LEN];
    for (int i = 0; i < HID_REPORT_LEN; i++) prev[i] = 0xFF;
    uint32_t last_ms = 0, last_print = 0;

    for (;;) {
        usb_poll();
        if (ms_ticks == last_ms) continue;
        last_ms = ms_ticks;

        adc[AX_X] = adc_read(STICK_X_CH);
        adc[AX_Y] = adc_read(STICK_Y_CH);
        adc[AX_RX] = adc_read(STICK2_X_CH);
        adc[AX_RY] = adc_read(STICK2_Y_CH);
        if (usb_rumble_new) { usb_rumble_new = 0; app.host_level = usb_rumble_level; }
        uint32_t duty = rumble_set(app_step(&app, hal_buttons(), adc, rep));
        uint16_t stable = app.deb.stable;

        int changed = 0;
        for (int i = 0; i < HID_REPORT_LEN; i++) if (rep[i] != prev[i]) changed = 1;
        if (changed || usb_configured()) usb_send_report(rep, HID_REPORT_LEN);

        led(stable ? 1 : (!usb_configured() && ((ms_ticks / 500) & 1)));

        if (changed || ms_ticks - last_print >= 500) {
            last_print = ms_ticks;
            uart_puts("HID ");
            for (int i = 0; i < HID_REPORT_LEN; i++) { uart_hex(rep[i], 2); uart_putc(' '); }
            uart_puts("x="); uart_dec(adc[AX_X]); uart_puts(" y="); uart_dec(adc[AX_Y]);
            uart_puts(" rx="); uart_dec(adc[AX_RX]); uart_puts(" ry="); uart_dec(adc[AX_RY]);
            uart_puts(" hat="); uart_dec(rep[2]);
            uart_puts(" rumble="); uart_dec(duty); uart_puts("% btn=");
            int any = 0;
            for (int i = 0; i < NBTN; i++) if ((stable >> i) & 1) { if (any) uart_putc('+'); uart_puts(buttons[i].name); any = 1; }
            if (!any) uart_puts("-");
            uart_puts("\r\n");
            for (int i = 0; i < HID_REPORT_LEN; i++) prev[i] = rep[i];
        }
    }
}
