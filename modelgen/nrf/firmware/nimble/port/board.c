/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * The nRF52840 under FreeRTOS, newlib and NimBLE: clocks, tick, the three
 * interrupts NimBLE uses, heap, faults.
 */
#include <errno.h>
#include <stdio.h>
#include <sys/types.h>
#include "nrf.h"
#include "FreeRTOS.h"
#include "task.h"
#include "nimble/nimble_npl.h"
#include "console/console.h"
#include "app.h"

int main(void);

/* Where Nordic's Reset_Handler goes after SystemInit() and after memory is set
 * up (startup_nrf_common.c is built with -D__START=app_start). */
void __attribute__((noreturn))
app_start(void)
{
    main();
    for (;;) {
    }
}

void
board_init(void)
{
    /* The 32768 Hz crystal feeds RTC0 (link layer) and RTC1 (tick). A board
     * without one can use LFCLKSRC_SRC_RC, but must then calibrate it and raise
     * BLE_LL_SCA to 500. The 32 MHz crystal is started by NimBLE itself. */
    NRF_CLOCK->LFCLKSRC = CLOCK_LFCLKSRC_SRC_Xtal;
    NRF_CLOCK->EVENTS_LFCLKSTARTED = 0;
    NRF_CLOCK->TASKS_LFCLKSTART = 1;
    while (NRF_CLOCK->EVENTS_LFCLKSTARTED == 0) {
    }
}

/* --- FreeRTOS tick, from RTC1 ------------------------------------------- */

void xPortSysTickHandler(void);

void
vPortSetupTimerInterrupt(void)
{
    NRF_RTC1->TASKS_STOP = 1;
    NRF_RTC1->TASKS_CLEAR = 1;
    NRF_RTC1->PRESCALER = 32768 / configTICK_RATE_HZ - 1;
    NRF_RTC1->EVENTS_TICK = 0;
    NRF_RTC1->INTENSET = RTC_INTENSET_TICK_Msk;
    NVIC_SetPriority(RTC1_IRQn, 7);
    NVIC_EnableIRQ(RTC1_IRQn);
    NRF_RTC1->TASKS_START = 1;
}

/* FreeRTOS calls this from its ...FromISR functions. It is part of port.c, but
 * only with assertions, which port.c is built without (FreeRTOSConfig.h). */
void
vPortValidateInterruptPriority(void)
{
    uint32_t ipsr = __get_IPSR();

    configASSERT(ipsr < 16 || NVIC_GetPriority((IRQn_Type)(ipsr - 16)) >=
                 configMAX_SYSCALL_INTERRUPT_PRIORITY >> (8 - configPRIO_BITS));
}

void
RTC1_IRQHandler(void)
{
    NRF_RTC1->EVENTS_TICK = 0;
    (void)NRF_RTC1->EVENTS_TICK;    /* so that the clear lands before we return */
    xPortSysTickHandler();
}

void
vApplicationIdleHook(void)
{
    __WFI();
}

/* --- NimBLE's interrupts ------------------------------------------------- */

static void (*s_radio_isr)(void);
static void (*s_rtc0_isr)(void);
static void (*s_rng_isr)(void);

/* NimBLE's FreeRTOS layer declares this function and leaves it to the port. */
void
npl_freertos_hw_set_isr(int irqn, void (*addr)(void))
{
    switch (irqn) {
    case RADIO_IRQn:
        s_radio_isr = addr;
        break;
    case RTC0_IRQn:
        s_rtc0_isr = addr;
        break;
    case RNG_IRQn:
        s_rng_isr = addr;
        break;
    default:
        configASSERT(0);
    }
}

void
RADIO_IRQHandler(void)
{
    s_radio_isr();
}

void
RTC0_IRQHandler(void)
{
    s_rtc0_isr();
}

void
RNG_IRQHandler(void)
{
    s_rng_isr();
}

/* --- newlib: one heap, safe between tasks --------------------------------- */

struct _reent;

void *
_sbrk(ptrdiff_t incr)
{
    extern char __heap_base, __heap_limit;      /* nrf_common.ld */
    static char *top = &__heap_base;
    char *old = top;

    if (incr > &__heap_limit - top) {
        errno = ENOMEM;
        return (void *)-1;
    }
    top += incr;
    return old;
}

void
__malloc_lock(struct _reent *r)
{
    (void)r;
    if (xTaskGetSchedulerState() != taskSCHEDULER_NOT_STARTED) {
        vTaskSuspendAll();
    }
}

void
__malloc_unlock(struct _reent *r)
{
    (void)r;
    if (xTaskGetSchedulerState() != taskSCHEDULER_NOT_STARTED) {
        xTaskResumeAll();
    }
}

/* --- faults: say what happened, then stop -------------------------------- */

static void __attribute__((noreturn))
halt(const char *text)
{
    __disable_irq();
    console_panic(text);
    for (;;) {
        __WFI();
    }
}

static void __attribute__((noreturn))
assert_at(const char *file, int line)
{
    static char text[96];
    const char *p;
    const char *name = file;

    for (p = file; *p; p++) {
        if (*p == '/' || *p == '\\') {
            name = p + 1;
        }
    }
    snprintf(text, sizeof text, "\r\nassert failed: %s:%d\r\n", name, line);
    halt(text);
}

void
app_assert_failed(const char *file, int line)
{
    assert_at(file, line);
}

void
__assert_func(const char *file, int line, const char *func, const char *expr)
{
    (void)func;
    (void)expr;
    assert_at(file, line);
}

void
vApplicationMallocFailedHook(void)
{
    halt("\r\nout of memory\r\n");
}

void
vApplicationStackOverflowHook(TaskHandle_t task, char *name)
{
    static char text[48];

    (void)task;
    snprintf(text, sizeof text, "\r\nstack overflow: %s\r\n", name);
    halt(text);
}

void
HardFault_Handler(void)
{
    static char text[80];

    snprintf(text, sizeof text, "\r\nhard fault: cfsr=%08lx bfar=%08lx\r\n",
             (unsigned long)SCB->CFSR, (unsigned long)SCB->BFAR);
    halt(text);
}
