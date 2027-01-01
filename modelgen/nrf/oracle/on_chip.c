/* SPDX-License-Identifier: MIT
 * The scenarios of oracle.c as firmware for the nRF52840 models. compare_bsim.py cuts the scenarios out of oracle.c into scenarios.inc: the same source runs on both.
 * Word 0x20000000 says which one. The scenario's clock starts when TIMER4 reaches START_TICK (16 MHz), or just before an edge of the 32 kHz clock. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "nrfx.h"
#include "hal/nrf_aar.h"
#include "hal/nrf_ccm.h"
#include "hal/nrf_clock.h"
#include "hal/nrf_ecb.h"
#include "hal/nrf_egu.h"
#include "hal/nrf_ppi.h"
#include "hal/nrf_radio.h"
#include "hal/nrf_rng.h"
#include "hal/nrf_rtc.h"
#include "hal/nrf_temp.h"
#include "hal/nrf_timer.h"

#define WHICH (*(volatile uint32_t *)0x20000000u)
#define TEXT  ((char *)0x20000100u)
static char *text;
static uint8_t pkt[264], buf2[264], scratch[300];
static uint32_t t0;
static bool started;

static uint32_t now(void) { nrf_timer_task_trigger(NRF_TIMER4, NRF_TIMER_TASK_CAPTURE5); return nrf_timer_cc_get(NRF_TIMER4, NRF_TIMER_CC_CHANNEL5); }
static void align(void) { if (!started) { started = true; while (now() < 32000) { } t0 = now(); } }
static void align_lf(void) {
  while (!(NRF_CLOCK->LFCLKSTAT == 0x10001)) { }
  nrf_rtc_task_trigger(NRF_RTC2, NRF_RTC_TASK_START);
  while (nrf_rtc_counter_get(NRF_RTC2) < 3) { }
  uint32_t c = nrf_rtc_counter_get(NRF_RTC2); while (nrf_rtc_counter_get(NRF_RTC2) == c) { }
  t0 = now() + 470; while ((int32_t)(now() - t0) < 0) { } started = true;      /* 29.4 us after an edge */
}
#define ROWS
static void row(const char *what);
#include "scenarios.inc"
static void row(const char *what) { strcpy(text, what); text += strlen(what); *text++ = '\n'; *text = 0; }

extern uint32_t __stack_top;
int main(void) {
  text = TEXT; *text = 0;
  S = &all[WHICH];
  memcpy(ccm_cipher_bad, ccm_cipher, 31); ccm_cipher_bad[5] ^= 1;
  nrf_timer_mode_set(NRF_TIMER4, NRF_TIMER_MODE_TIMER); nrf_timer_bit_width_set(NRF_TIMER4, NRF_TIMER_BIT_WIDTH_32); nrf_timer_prescaler_set(NRF_TIMER4, 0);
  nrf_timer_task_trigger(NRF_TIMER4, NRF_TIMER_TASK_START);
  nrf_clock_task_trigger(NRF_CLOCK, NRF_CLOCK_TASK_HFCLKSTART);
  while (!nrf_clock_event_check(NRF_CLOCK, NRF_CLOCK_EVENT_HFCLKSTARTED)) { }
  S->setup(S);
  align();
  for (int n = 0; S->step && n < 2 && S->step_at[n]; n++) { while (now() - t0 < S->step_at[n] * 16) { } S->step(n); }
  if (S->end < 100000) { while (now() - t0 < S->end * 16) { } dump(); }
  for (;;) __WFE();
}
void SystemInit(void) {}
__attribute__((noreturn)) static void reset(void) { extern uint32_t __data_start, __data_end, __data_load, __bss_start, __bss_end;
  for (uint32_t *d = &__data_start, *s = &__data_load; d < &__data_end;) *d++ = *s++;
  for (uint32_t *d = &__bss_start; d < &__bss_end;) *d++ = 0;
  main(); for (;;) { } }
__attribute__((section(".vectors"), used)) static void *const vectors[64] = { &__stack_top, reset };
void _sbrk(void) {}
