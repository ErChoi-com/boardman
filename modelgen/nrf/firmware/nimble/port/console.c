/*
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include "nrf.h"
#include "FreeRTOS.h"
#include "semphr.h"
#include "console/console.h"

#define TX_PIN  6   /* P0.06 */

static StaticSemaphore_t s_lock_mem;
static SemaphoreHandle_t s_lock;
static char s_buf[192];     /* EasyDMA reads RAM only, never flash */

void
console_init(void)
{
    NRF_P0->OUTSET = 1UL << TX_PIN;
    NRF_P0->DIRSET = 1UL << TX_PIN;
    NRF_UARTE0->PSEL.TXD = TX_PIN;
    NRF_UARTE0->PSEL.RXD = UARTE_PSEL_RXD_CONNECT_Msk;     /* not connected */
    NRF_UARTE0->PSEL.CTS = UARTE_PSEL_CTS_CONNECT_Msk;
    NRF_UARTE0->PSEL.RTS = UARTE_PSEL_RTS_CONNECT_Msk;
    NRF_UARTE0->BAUDRATE = UARTE_BAUDRATE_BAUDRATE_Baud115200;
    NRF_UARTE0->CONFIG = 0;
    NRF_UARTE0->ENABLE = UARTE_ENABLE_ENABLE_Enabled;
    s_lock = xSemaphoreCreateMutexStatic(&s_lock_mem);
}

static void
uart_write(const char *ram, size_t len)
{
    if (len == 0) {
        return;
    }
    NRF_UARTE0->EVENTS_ENDTX = 0;
    NRF_UARTE0->EVENTS_TXSTOPPED = 0;
    NRF_UARTE0->TXD.PTR = (uint32_t)ram;
    NRF_UARTE0->TXD.MAXCNT = len;
    NRF_UARTE0->TASKS_STARTTX = 1;
    while (NRF_UARTE0->EVENTS_ENDTX == 0) {
    }
    /* Without a stop the transmitter keeps the 16 MHz clock running. */
    NRF_UARTE0->TASKS_STOPTX = 1;
    while (NRF_UARTE0->EVENTS_TXSTOPPED == 0) {
    }
}

int
console_vprintf(const char *fmt, va_list ap)
{
    int n;
    int os = xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;

    if (os) {
        xSemaphoreTake(s_lock, portMAX_DELAY);
    }
    n = vsnprintf(s_buf, sizeof s_buf, fmt, ap);
    if (n > (int)sizeof s_buf - 1) {
        n = sizeof s_buf - 1;
    }
    if (n > 0) {
        uart_write(s_buf, n);
    }
    if (os) {
        xSemaphoreGive(s_lock);
    }
    return n;
}

int
console_printf(const char *fmt, ...)
{
    va_list ap;
    int n;

    va_start(ap, fmt);
    n = console_vprintf(fmt, ap);
    va_end(ap);
    return n;
}

void
console_panic(const char *text)
{
    size_t len = strlen(text);

    while (len > 0) {
        size_t part = len < sizeof s_buf ? len : sizeof s_buf;

        memcpy(s_buf, text, part);
        uart_write(s_buf, part);
        text += part;
        len -= part;
    }
}
