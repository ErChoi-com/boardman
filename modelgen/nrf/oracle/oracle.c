/* SPDX-License-Identifier: MIT
 * Runs register-level scenarios on BabbleSim's nRF52833 models without a CPU image, and logs every peripheral event.
 * A scenario is setup() at time 0 and a list of things hardware (PPI, shorts) or step() does later; README.md has each in words.
 *   oracle list                                  names, and how many devices each needs
 *   oracle <sim id> dut  <scenario> <log file>   the chip under test (device 0)
 *   oracle <sim id> peer <scenario>              the partner that puts packets on the air (device 1); it uses no radio model */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "bs_types.h"
#include "bs_tracing.h"
#include "bs_cmd_line.h"
#include "bs_dynargs.h"
#include "bs_rand_main.h"
#include "bs_pc_2G4.h"
#include "bs_pc_2G4_utils.h"
#include "nsi_cmdline_main_if.h"
#include "nsi_cpu_ctrl.h"
#include "nsi_cpu_if.h"
#include "nsi_hw_scheduler.h"
#include "nsi_hws_models_if.h"
#include "nsi_main.h"
#include "nsi_tasks.h"
#include "nsi_tracing.h"
#include "nsi_errno.h"
#include "NRF_HWLowL.h"
#include "NRF_PPI.h"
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

#define T0 100u            /* when the first task is fired, in us after TIMER0 (or the block itself) was started */
#define AA 0x8E89BED6u
#define CRC_INIT 0x555555u
enum { M1, M2 };           /* LE 1M, LE 2M */

typedef struct { uint32_t at; uint8_t mode; uint32_t aa; uint8_t len; const uint8_t *body; uint8_t s0, flip; } air_t; /* at 0: none */
typedef struct scen {
  const char *name;
  void (*setup)(const struct scen *);
  uint32_t end;            /* the log stops after this microsecond; the radio must be idle then */
  uint8_t mode, fast, len; /* radio */
  uint32_t a, b, c;        /* whatever setup() wants */
  void (*step)(int n);     /* software's own accesses, at step_at[n] */
  uint32_t step_at[2];
  air_t air;
} scen_t;

/* ---- log ---- */
static const char *const event_name[NUMBER_PPI_EVENTS] = {
#include "event_names.inc"
};
static const scen_t *S;
static FILE *out;
static uint8_t pkt[264], buf2[264], scratch[300];

static void row(const char *what) { fprintf(out, "%s,%llu,%s\n", S->name, (unsigned long long)nsi_hws_get_time(), what); }
static void row_u(const char *reg, int i, uint32_t v) {
  char t[80];
  if (i >= 0) snprintf(t, sizeof t, "REG %s[%d]=%lu", reg, i, (unsigned long)v);
  else snprintf(t, sizeof t, "REG %s=%lu", reg, (unsigned long)v);
  row(t);
}
static void row_mem(const char *what, const uint8_t *p, int n) {
  char t[600]; int k = snprintf(t, sizeof t, "MEM %s=", what);
  for (int i = 0; i < n; i++) k += snprintf(t + k, sizeof t - k, "%02x", p[i]);
  row(t);
}
void __real_nrf_ppi_event(ppi_event_types_t e);
void __wrap_nrf_ppi_event(ppi_event_types_t e) { if (out) row(event_name[e]); __real_nrf_ppi_event(e); }

/* ---- building blocks; TIMER0 in 1 MHz steps is the scenario's clock ---- */
#define EEP(block, p, ev) ((uint32_t)nrf_##block##_event_address_get(p, ev))
#define TEP(block, p, tk) ((uint32_t)nrf_##block##_task_address_get(p, tk))
#define CMP(t, n) EEP(timer, t, nrf_timer_compare_event_get(n))
#define EGU(n) TEP(egu, NRF_EGU0, nrf_egu_trigger_task_get(n))
static void link_(int ch, uint32_t eep, uint32_t tep) { nrf_ppi_channel_endpoint_setup(NRF_PPI, ch, eep, tep); nrf_ppi_channel_enable(NRF_PPI, ch); }
static void timer(NRF_TIMER_Type *t, int prescaler) {
  nrf_timer_mode_set(t, NRF_TIMER_MODE_TIMER);
  nrf_timer_bit_width_set(t, NRF_TIMER_BIT_WIDTH_32);
  nrf_timer_prescaler_set(t, prescaler);
}
static void go(NRF_TIMER_Type *t) { nrf_timer_task_trigger(t, NRF_TIMER_TASK_START); }

static void radio(const scen_t *s, bool s1incl) {
  static const nrf_radio_mode_t mode[] = { NRF_RADIO_MODE_BLE_1MBIT, NRF_RADIO_MODE_BLE_2MBIT };
  nrf_clock_task_trigger(NRF_CLOCK, NRF_CLOCK_TASK_HFCLKSTART);
  nrf_radio_mode_set(NRF_RADIO, mode[s->mode]);
  nrf_radio_modecnf0_set(NRF_RADIO, s->fast, RADIO_MODECNF0_DTX_Center);
  nrf_radio_packet_conf_t c = { .lflen = 8, .s0len = 1, .s1incl = s1incl, .maxlen = 255, .balen = 3, .whiteen = true,
    .plen = s->mode == M1 ? NRF_RADIO_PREAMBLE_LENGTH_8BIT : NRF_RADIO_PREAMBLE_LENGTH_16BIT };
  nrf_radio_packet_configure(NRF_RADIO, &c);
  nrf_radio_base0_set(NRF_RADIO, AA << 8);
  nrf_radio_prefix0_set(NRF_RADIO, AA >> 24);
  nrf_radio_txaddress_set(NRF_RADIO, 0);
  nrf_radio_rxaddresses_set(NRF_RADIO, 1);
  nrf_radio_crc_configure(NRF_RADIO, 3, NRF_RADIO_CRC_ADDR_SKIP, 0x65B);
  nrf_radio_crcinit_set(NRF_RADIO, CRC_INIT);
  nrf_radio_frequency_set(NRF_RADIO, 2402);
  nrf_radio_datawhiteiv_set(NRF_RADIO, 37);
  nrf_radio_ifs_set(NRF_RADIO, 150);
  nrf_radio_packetptr_set(NRF_RADIO, pkt);
  timer(NRF_TIMER0, 4);
  nrf_timer_cc_set(NRF_TIMER0, 0, T0);
}
static void fill(uint8_t *p, int s1, uint8_t s0, int len) { p[0] = s0; p[1] = len; p[2] = 0; for (int i = 0; i < len; i++) p[2 + s1 + i] = i; }
#define SH_BASE (RADIO_SHORTS_READY_START_Msk | RADIO_SHORTS_END_DISABLE_Msk)
enum { TXEN_CH = 1u << 20, RXEN_CH = 1u << 21, DISABLE_CH = 1u << 22 }; /* the fixed PPI channels */
static void start(uint32_t shorts, uint32_t ppi) { nrf_radio_shorts_set(NRF_RADIO, shorts); nrf_ppi_channels_enable(NRF_PPI, ppi); go(NRF_TIMER0); }

/* ---- radio scenarios ---- */
static void s_tx(const scen_t *s) { radio(s, false); fill(pkt, 0, 2, s->len); start(SH_BASE, TXEN_CH); }
static void s_tx_bcc(const scen_t *s) {
  radio(s, false); fill(pkt, 0, 2, s->len); nrf_radio_bcc_set(NRF_RADIO, s->a);
  start(SH_BASE | RADIO_SHORTS_ADDRESS_BCSTART_Msk, TXEN_CH);
}
static void s_tx_cut(const scen_t *s) { /* a: cut at; b: 1 STOP, 0 DISABLE */
  radio(s, false); fill(pkt, 0, 2, s->len); nrf_timer_cc_set(NRF_TIMER0, 1, s->a);
  if (s->b) link_(0, CMP(NRF_TIMER0, 1), TEP(radio, NRF_RADIO, NRF_RADIO_TASK_STOP));
  start(SH_BASE, TXEN_CH | (s->b ? 0 : DISABLE_CH));
}
static void s_rx(const scen_t *s) { /* a: DISABLE at (0 never); b: bits for BCC (0 none) */
  radio(s, false);
  if (s->a) nrf_timer_cc_set(NRF_TIMER0, 1, s->a);
  if (s->b) nrf_radio_bcc_set(NRF_RADIO, s->b);
  start(SH_BASE | RADIO_SHORTS_ADDRESS_RSSISTART_Msk | (s->b ? RADIO_SHORTS_ADDRESS_BCSTART_Msk : 0), RXEN_CH | (s->a ? DISABLE_CH : 0));
}
static void s_dev(const scen_t *s) { /* device address match; a: the address's first byte */
  radio(s, false);
  nrf_radio_dab_set(NRF_RADIO, 0x03020100u | s->a, 0); nrf_radio_dap_set(NRF_RADIO, 0x0504, 0); nrf_radio_dacnf_set(NRF_RADIO, 1, 0);
  start(SH_BASE, RXEN_CH);
}
static void s_rxtx(const scen_t *s) { radio(s, false); start(SH_BASE | RADIO_SHORTS_DISABLED_TXEN_Msk, RXEN_CH); }
static void s_txrx(const scen_t *s) { radio(s, false); fill(pkt, 0, 2, s->len); start(SH_BASE | RADIO_SHORTS_DISABLED_RXEN_Msk, TXEN_CH); }
static void s_chain(const scen_t *s) {
  static const nrf_radio_event_t ev[] = { NRF_RADIO_EVENT_READY, NRF_RADIO_EVENT_ADDRESS, NRF_RADIO_EVENT_PAYLOAD, NRF_RADIO_EVENT_DISABLED };
  radio(s, false); fill(pkt, 0, 2, s->len);
  timer(NRF_TIMER1, 0);
  link_(0, CMP(NRF_TIMER0, 0), TEP(radio, NRF_RADIO, NRF_RADIO_TASK_TXEN));
  nrf_ppi_fork_endpoint_setup(NRF_PPI, 0, TEP(timer, NRF_TIMER1, NRF_TIMER_TASK_START));
  for (int i = 0; i < 4; i++) link_(1 + i, EEP(radio, NRF_RADIO, ev[i]), TEP(timer, NRF_TIMER1, nrf_timer_capture_task_get(i)));
  start(SH_BASE, (1u << 26) | (1u << 27)); /* ADDRESS and END into TIMER0 CC[1] and CC[2] */
}

/* ---- CCM: key, IV and packet of the Core specification's sample data (Vol 6 Part C 1) ---- */
static struct __attribute__((packed)) { uint8_t key[16]; uint64_t counter; uint8_t dir; uint8_t iv[8]; } ccm_cnf = {
  { 0x99, 0xAD, 0x1B, 0x52, 0x26, 0xA3, 0x7E, 0x3E, 0x05, 0x8E, 0x3B, 0x8E, 0x27, 0xC2, 0xC6, 0x66 }, 1, 1,
  { 0x24, 0xAB, 0xDC, 0xBA, 0xBE, 0xBA, 0xAF, 0xDE } };
static const uint8_t ccm_plain[27] = { 0x17, 0x00, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6A, 0x6B, 0x6C, 0x6D, 0x6E, 0x6F, 0x70, 0x71,
  0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x30 };
static const uint8_t ccm_cipher[31] = { 0x7A, 0x70, 0xD6, 0x64, 0x15, 0x22, 0x6D, 0xF2, 0x6B, 0x17, 0x83, 0x9A, 0x06, 0x04, 0x05, 0x59, 0x6B,
  0xD6, 0x56, 0x4F, 0x79, 0x6B, 0x5B, 0x9C, 0xE6, 0xFF, 0x32, 0xF7, 0x5A, 0x6D, 0x33 };
static uint8_t ccm_cipher_bad[31];
static void ccm(nrf_ccm_mode_t mode, uint8_t *in, uint8_t *to, uint32_t shorts) {
  nrf_ccm_config_t c = { .mode = mode, .datarate = NRF_CCM_DATARATE_1M, .length = NRF_CCM_LENGTH_EXTENDED };
  nrf_ccm_enable(NRF_CCM); nrf_ccm_configure(NRF_CCM, &c);
  nrf_ccm_cnfptr_set(NRF_CCM, (const nrf_ccm_cnf_t *)&ccm_cnf);
  nrf_ccm_inptr_set(NRF_CCM, (const uint32_t *)in); nrf_ccm_outptr_set(NRF_CCM, (const uint32_t *)to);
  nrf_ccm_scratchptr_set(NRF_CCM, (const uint32_t *)scratch);
  nrf_ccm_shorts_set(NRF_CCM, shorts);
}
static void plain(uint8_t *p) { p[0] = 0x0E; p[1] = 27; p[2] = 0; memcpy(p + 3, ccm_plain, 27); }
static void s_ccm_enc(const scen_t *s) { plain(buf2); ccm(NRF_CCM_MODE_ENCRYPTION, buf2, pkt, CCM_SHORTS_ENDKSGEN_CRYPT_Msk); }
static void st_ccm(int n) { nrf_ccm_task_trigger(NRF_CCM, NRF_CCM_TASK_KSGEN); }
static void s_ccm_tx(const scen_t *s) {
  radio(s, true); plain(buf2); ccm(NRF_CCM_MODE_ENCRYPTION, buf2, pkt, CCM_SHORTS_ENDKSGEN_CRYPT_Msk);
  start(SH_BASE, TXEN_CH | 1u << 24);
}
static void s_ccm_rx(const scen_t *s) { radio(s, true); ccm(NRF_CCM_MODE_DECRYPTION, pkt, buf2, 0); start(SH_BASE, RXEN_CH | 1u << 24 | 1u << 25); }

/* ---- AAR: IRK and address of the Core specification's sample data (Vol 3 Part H D.7) ---- */
static const uint8_t irk[3][16] = { { 1 }, { 0xEC, 0x02, 0x34, 0xA3, 0x57, 0xC8, 0xAD, 0x05, 0x34, 0x10, 0x10, 0xA6, 0x0A, 0x39, 0x7D, 0x9B }, { 3 } };
static const uint8_t rpa[6] = { 0xAA, 0xFB, 0x0D, 0x94, 0x81, 0x70 };
static void aar(const scen_t *s) {
  nrf_aar_enable(NRF_AAR); nrf_aar_irk_pointer_set(NRF_AAR, s->a == 2 ? irk[2] : irk[0]); nrf_aar_irk_number_set(NRF_AAR, s->a == 2 ? 1 : 3);
  nrf_aar_addr_pointer_set(NRF_AAR, pkt); nrf_aar_scratch_pointer_set(NRF_AAR, scratch);
}
static void s_aar(const scen_t *s) { /* a: 2 takes only an IRK that doesn't match */
  memcpy(pkt + 3, rpa, 6); aar(s); timer(NRF_TIMER0, 4); nrf_timer_cc_set(NRF_TIMER0, 0, T0);
  link_(0, CMP(NRF_TIMER0, 0), TEP(aar, NRF_AAR, NRF_AAR_TASK_START)); go(NRF_TIMER0);
}
static void s_aar_rx(const scen_t *s) {
  radio(s, true); aar(s); nrf_radio_bcc_set(NRF_RADIO, 64);
  start(SH_BASE | RADIO_SHORTS_ADDRESS_BCSTART_Msk, RXEN_CH | 1u << 23);
}

/* ---- TIMER, PPI ---- */
static void s_timer(const scen_t *s) { /* len: prescaler; a, b: CC[0], CC[1]; c: shorts */
  timer(NRF_TIMER1, s->len); nrf_timer_cc_set(NRF_TIMER1, 0, s->a); nrf_timer_cc_set(NRF_TIMER1, 1, s->b);
  nrf_timer_shorts_set(NRF_TIMER1, s->c); go(NRF_TIMER1);
}
static void s_timer8(const scen_t *s) { timer(NRF_TIMER1, 4); nrf_timer_bit_width_set(NRF_TIMER1, NRF_TIMER_BIT_WIDTH_8); nrf_timer_cc_set(NRF_TIMER1, 0, 200); go(NRF_TIMER1); }
static void s_count(const scen_t *s) {
  timer(NRF_TIMER1, 4); nrf_timer_cc_set(NRF_TIMER1, 0, 50); nrf_timer_shorts_set(NRF_TIMER1, TIMER_SHORTS_COMPARE0_CLEAR_Msk);
  timer(NRF_TIMER2, 4); nrf_timer_mode_set(NRF_TIMER2, NRF_TIMER_MODE_COUNTER); nrf_timer_cc_set(NRF_TIMER2, 0, 3); nrf_timer_cc_set(NRF_TIMER2, 1, 5);
  link_(0, CMP(NRF_TIMER1, 0), TEP(timer, NRF_TIMER2, NRF_TIMER_TASK_COUNT)); go(NRF_TIMER2); go(NRF_TIMER1);
}
static void s_stopstart(const scen_t *s) { /* TIMER0 stops TIMER1 at 100, starts it again at 250 */
  timer(NRF_TIMER0, 4); nrf_timer_cc_set(NRF_TIMER0, 0, 100); nrf_timer_cc_set(NRF_TIMER0, 1, 250);
  timer(NRF_TIMER1, 4); nrf_timer_cc_set(NRF_TIMER1, 0, 180);
  link_(0, CMP(NRF_TIMER0, 0), TEP(timer, NRF_TIMER1, NRF_TIMER_TASK_STOP)); link_(1, CMP(NRF_TIMER0, 1), TEP(timer, NRF_TIMER1, NRF_TIMER_TASK_START));
  go(NRF_TIMER1); go(NRF_TIMER0);
}
static void s_group(const scen_t *s) {
  timer(NRF_TIMER0, 4); for (int i = 0; i < 4; i++) nrf_timer_cc_set(NRF_TIMER0, i, 100 * (i + 1));
  nrf_timer_shorts_set(NRF_TIMER0, TIMER_SHORTS_COMPARE3_CLEAR_Msk);
  link_(0, CMP(NRF_TIMER0, 0), EGU(0)); link_(1, CMP(NRF_TIMER0, 2), EGU(1)); link_(4, CMP(NRF_TIMER0, 2), EGU(2));
  nrf_ppi_channels_group_set(NRF_PPI, 3, NRF_PPI_CHANNEL_GROUP0);
  link_(2, CMP(NRF_TIMER0, 1), nrf_ppi_task_group_disable_address_get(NRF_PPI, NRF_PPI_CHANNEL_GROUP0));
  link_(3, CMP(NRF_TIMER0, 3), nrf_ppi_task_group_enable_address_get(NRF_PPI, NRF_PPI_CHANNEL_GROUP0));
  go(NRF_TIMER0);
}
static void s_oneshot(const scen_t *s) {
  timer(NRF_TIMER0, 4); nrf_timer_cc_set(NRF_TIMER0, 0, 100); nrf_timer_shorts_set(NRF_TIMER0, TIMER_SHORTS_COMPARE0_CLEAR_Msk);
  link_(0, CMP(NRF_TIMER0, 0), EGU(0)); nrf_ppi_channels_group_set(NRF_PPI, 1, NRF_PPI_CHANNEL_GROUP1);
  nrf_ppi_fork_endpoint_setup(NRF_PPI, 0, nrf_ppi_task_group_disable_address_get(NRF_PPI, NRF_PPI_CHANNEL_GROUP1)); go(NRF_TIMER0);
}

/* ---- RTC: the low-frequency clock's first tick is at time 0 ---- */
static void s_rtc(const scen_t *s) { /* len: prescaler; a, b: CC[0], CC[1]; c: 1 TRIGOVRFLW at the start, 2 CLEAR over PPI at 200 us, 3 TICK on */
  nrf_clock_lf_src_set(NRF_CLOCK, NRF_CLOCK_LFCLK_XTAL); nrf_clock_task_trigger(NRF_CLOCK, NRF_CLOCK_TASK_LFCLKSTART);
  nrf_rtc_prescaler_set(NRF_RTC0, s->len); nrf_rtc_cc_set(NRF_RTC0, 0, s->a); nrf_rtc_cc_set(NRF_RTC0, 1, s->b);
  nrf_rtc_event_enable(NRF_RTC0, (s->c == 3 ? RTC_EVTEN_TICK_Msk : 0) | RTC_EVTEN_OVRFLW_Msk | RTC_EVTEN_COMPARE0_Msk | RTC_EVTEN_COMPARE1_Msk);
  nrf_rtc_task_trigger(NRF_RTC0, NRF_RTC_TASK_START);
  if (s->c == 1) nrf_rtc_task_trigger(NRF_RTC0, NRF_RTC_TASK_TRIGGER_OVERFLOW);
  if (s->c == 2) {
    timer(NRF_TIMER0, 4); nrf_timer_cc_set(NRF_TIMER0, 0, 200);
    link_(0, CMP(NRF_TIMER0, 0), TEP(rtc, NRF_RTC0, NRF_RTC_TASK_CLEAR)); go(NRF_TIMER0);
  }
}

/* ---- RNG, TEMP, ECB ---- */
static void s_rng(const scen_t *s) { /* a: bias correction; b: VALRDY_STOP */
  if (s->a) nrf_rng_error_correction_enable(NRF_RNG);
  if (s->b) nrf_rng_shorts_enable(NRF_RNG, NRF_RNG_SHORT_VALRDY_STOP_MASK);
  timer(NRF_TIMER0, 4); nrf_timer_cc_set(NRF_TIMER0, 0, T0);
  link_(0, CMP(NRF_TIMER0, 0), TEP(rng, NRF_RNG, NRF_RNG_TASK_START)); go(NRF_TIMER0);
}
static void s_none(const scen_t *s) { }
static void st_temp(int n) { nrf_temp_task_trigger(NRF_TEMP, NRF_TEMP_TASK_START); }
static uint8_t ecb_data[48]; /* FIPS-197 C.1 */
static void s_ecb(const scen_t *s) { for (int i = 0; i < 16; i++) { ecb_data[i] = i; ecb_data[16 + i] = 0x11 * i; } nrf_ecb_data_pointer_set(NRF_ECB, ecb_data); }
static void st_ecb(int n) { nrf_ecb_task_trigger(NRF_ECB, n ? NRF_ECB_TASK_STOPECB : NRF_ECB_TASK_STARTECB); }

/* ---- what is read at the end ---- */
static void dump(void) {
  void (*f)(const scen_t *) = S->setup;
  static NRF_TIMER_Type *const t[] = { NRF_TIMER0, NRF_TIMER1 };
  if (f == s_chain) {
    for (int i = 1; i < 3; i++) row_u("TIMER0.CC", i, nrf_timer_cc_get(t[0], i));
    for (int i = 0; i < 4; i++) row_u("TIMER1.CC", i, nrf_timer_cc_get(t[1], i));
  }
  if (S->air.at) { /* receivers */
    row_u("RADIO.CRCSTATUS", -1, NRF_RADIO->CRCSTATUS); char t[40]; snprintf(t, sizeof t, "REG RADIO.RXCRC=0x%06lx", (unsigned long)nrf_radio_rxcrc_get(NRF_RADIO)); row(t);
    row_mem("PACKETPTR", pkt, 8);
  }
  if (f == s_dev) row_u("RADIO.DAI", -1, nrf_radio_dai_get(NRF_RADIO));
  if (f == s_ccm_enc || f == s_ccm_tx) row_mem("CCM.OUT", pkt, 34);
  if (f == s_ccm_rx) { row_u("CCM.MICSTATUS", -1, nrf_ccm_micstatus_get(NRF_CCM)); row_mem("CCM.OUT", buf2, 30); }
  if (f == s_aar || f == s_aar_rx) row_u("AAR.STATUS", -1, nrf_aar_resolution_status_get(NRF_AAR));
  if (f == s_rtc) row_u("RTC0.COUNTER", -1, nrf_rtc_counter_get(NRF_RTC0));
  if (S->step == st_temp) row_u("TEMP.TEMP", -1, nrf_temp_result_get(NRF_TEMP));
  if (f == s_ecb) row_mem("ECB.CIPHERTEXT", ecb_data + 32, 16);
}

#define CLR TIMER_SHORTS_COMPARE0_CLEAR_Msk
#define STP TIMER_SHORTS_COMPARE0_STOP_Msk
#define TXS(m, M, L) { "tx_" m "_fast_p" #L, s_tx, 2800, M, 1, L }, { "tx_" m "_slow_p" #L, s_tx, 2800, M, 0, L }
#define TXM(m, M) TXS(m, M, 0), TXS(m, M, 9), TXS(m, M, 37), TXS(m, M, 251)
#define AIR(at, m, L) { at, m, AA, L, NULL, 2, 0 }
static const scen_t all[] = {
  TXM("1m", M1), TXM("2m", M2),
  { "tx_1m_bcc", s_tx_bcc, 800, M1, 1, 9, 16 }, { "tx_2m_bcc", s_tx_bcc, 800, M2, 1, 9, 16 },
  { "tx_1m_disable_mid", s_tx_cut, 800, M1, 1, 37, 300, 0 }, { "tx_1m_stop_mid", s_tx_cut, 800, M1, 1, 37, 300, 1 },
  { "rx_1m_ok", s_rx, 1200, M1, 1, 0, .air = AIR(300, M1, 37) }, { "rx_2m_ok", s_rx, 1200, M2, 1, 0, .air = AIR(300, M2, 37) },
  { "rx_1m_slow_ok", s_rx, 1200, M1, 0, 0, .air = AIR(300, M1, 37) }, { "rx_2m_slow_ok", s_rx, 1200, M2, 0, 0, .air = AIR(300, M2, 37) },
  { "rx_1m_badcrc", s_rx, 1200, M1, 1, 0, .air = { 300, M1, AA, 37, NULL, 2, 1 } },
  { "rx_2m_badcrc", s_rx, 1200, M2, 1, 0, .air = { 300, M2, AA, 37, NULL, 2, 1 } },
  { "rx_1m_otheraddr", s_rx, 1200, M1, 1, 0, 1000, .air = { 300, M1, 0x71764129, 37, NULL, 2, 0 } },
  { "rx_1m_late", s_rx, 1200, M1, 1, 0, 1000, .air = AIR(130, M1, 37) },
  { "rx_1m_disable_mid", s_rx, 1200, M1, 1, 0, 500, .air = AIR(300, M1, 37) },
  { "rx_1m_bcc", s_rx, 1200, M1, 1, 0, 0, 64, .air = AIR(300, M1, 37) }, { "rx_2m_bcc", s_rx, 1200, M2, 1, 0, 0, 64, .air = AIR(300, M2, 37) },
  { "rx_1m_devmatch", s_dev, 1200, M1, 1, 0, 0, .air = AIR(300, M1, 12) }, { "rx_1m_devmiss", s_dev, 1200, M1, 1, 0, 0x55, .air = AIR(300, M1, 12) },
  { "rxtx_tifs150_1m", s_rxtx, 950, M1, 0, 0, .air = AIR(400, M1, 9) }, { "rxtx_tifs150_2m", s_rxtx, 800, M2, 0, 0, .air = AIR(400, M2, 9) },
  { "rxtx_fast_1m", s_rxtx, 780, M1, 1, 0, .air = AIR(400, M1, 9) },
  { "txrx_tifs150_1m", s_txrx, 800, M1, 0, 9, .air = { 544, M1, AA, 9, NULL, 1, 0 } }, { "txrx_tifs150_2m", s_txrx, 650, M2, 0, 9, .air = { 471, M2, AA, 9, NULL, 1, 0 } },
  { "chain_1m", s_chain, 800, M1, 1, 9 }, { "chain_2m", s_chain, 800, M2, 1, 9 },
  { "ccm_encrypt", s_ccm_enc, 300, .step = st_ccm, .step_at = { T0 } },
  { "ccm_tx_1m", s_ccm_tx, 800, M1, 1, 1 },
  { "ccm_rx_1m", s_ccm_rx, 800, M1, 1, 0, .air = { 300, M1, AA, 31, ccm_cipher, 0x0E, 0 } },
  { "ccm_rx_1m_badmic", s_ccm_rx, 800, M1, 1, 0, .air = { 300, M1, AA, 31, ccm_cipher_bad, 0x0E, 0 } },
  { "ccm_rx_1m_badcrc", s_ccm_rx, 800, M1, 1, 0, .air = { 300, M1, AA, 31, ccm_cipher, 0x0E, 1 } },
  { "aar_match", s_aar, 300, .a = 0 }, { "aar_nomatch", s_aar, 300, .a = 2 },
  { "aar_rx_1m", s_aar_rx, 800, M1, 1, 0, .air = { 300, M1, AA, 6, rpa, 0x40, 0 } },
  { "timer_p0_clear", s_timer, 350, .len = 0, .a = 1600, .b = 800, .c = CLR }, { "timer_p1_clear", s_timer, 350, .len = 1, .a = 800, .b = 400, .c = CLR },
  { "timer_p4_clear", s_timer, 350, .len = 4, .a = 100, .b = 37, .c = CLR }, { "timer_p5_clear", s_timer, 700, .len = 5, .a = 100, .b = 37, .c = CLR },
  { "timer_p9_clear", s_timer, 500, .len = 9, .a = 4, .b = 3, .c = CLR }, { "timer_p4_stop", s_timer, 350, .len = 4, .a = 100, .b = 120, .c = STP },
  { "timer_p0_fraction", s_timer, 350, .len = 0, .a = 1601, .b = 807, .c = CLR },
  { "timer_8bit_wrap", s_timer8, 800 }, { "timer_count", s_count, 300 }, { "timer_stop_start", s_stopstart, 500 },
  { "ppi_group", s_group, 1000 }, { "ppi_group_oneshot", s_oneshot, 350 },
  { "rtc_compare", s_rtc, 400, .len = 0, .a = 3, .b = 10 }, { "rtc_prescaler7", s_rtc, 1500, .len = 7, .a = 2, .b = 5 },
  { "rtc_trigovrflw", s_rtc, 700, .a = 2, .b = 0xFFFFF8, .c = 1 }, { "rtc_clear", s_rtc, 700, .a = 16, .b = 5, .c = 2 },
  { "rtc_tick", s_rtc, 400, .a = 3, .b = 10, .c = 3 }, { "rtc_overflow", s_rtc, 512000100, .a = 0xFFFFFF, .b = 2 },
  { "rng_raw", s_rng, 500 }, { "rng_bias", s_rng, 700, .a = 1 }, { "rng_short_stop", s_rng, 500, .b = 1 },
  { "temp", s_none, 300, .step = st_temp, .step_at = { T0 } },
  { "ecb", s_ecb, 300, .step = st_ecb, .step_at = { T0 } }, { "ecb_stop", s_ecb, 300, .step = st_ecb, .step_at = { T0, T0 + 3 } },
};

/* ---- the partner: one packet whose preamble starts at air.at ---- */
static uint32_t crc24(const uint8_t *p, int n) { /* x^24+x^10+x^9+x^6+x^4+x^3+x+1, bits in air order */
  uint32_t r = 0; for (int i = 0; i < 24; i++) r |= (CRC_INIT >> i & 1) << (23 - i);
  while (n--) { r ^= *p++; for (int i = 0; i < 8; i++) r = r >> 1 ^ (r & 1 ? 0xDA6000 : 0); }
  return r;
}
static int peer(const char *sim) {
  const air_t *a = &S->air; uint8_t p[264]; int n = a->len + 2;
  fill(p, 0, a->s0, a->len); if (a->body) memcpy(p + 2, a->body, a->len);
  uint32_t c = crc24(p, n) ^ a->flip; for (int i = 0; i < 3; i++) p[n++] = c >> (8 * i);
  int us = a->mode == M1 ? 8 * (1 + 4 + n) : 4 * (2 + 4 + n);
  p2G4_txv2_t t = { .start_tx_time = a->at, .start_packet_time = a->at, .end_tx_time = a->at + us - 1, .end_packet_time = a->at + us - 1,
    .abort = { TIME_NEVER, TIME_NEVER }, .phy_address = a->aa, .packet_size = n };
  t.radio_params.modulation = a->mode == M1 ? P2G4_MOD_BLE : P2G4_MOD_BLE2M;
  p2G4_freq_t mhz; p2G4_freq_from_d(2, 1, &mhz); t.radio_params.center_freq = mhz;
  p2G4_tx_done_t d;
  if (p2G4_dev_initcom_nc(1, sim, "2G4")) return 2;
  if (p2G4_dev_req_txv2_nc_b(&t, p, &d) == P2G4_MSG_TX_END) p2G4_dev_disconnect_nc();
  return 0;
}

/* ---- what the native simulator and the models ask of whoever links them ---- */
static const char *sim_id;
static bs_args_struct_t *args;
void bs_add_extra_dynargs(bs_args_struct_t *a) { bs_add_dynargs(&args, a); }
void nsi_register_extra_args(int argc, char *argv[]) { }
static uint8_t cleanup(void) { return nsi_exit_inner(3); }
void nsi_handle_cmd_line(int argc, char *argv[]) {
  const int n = sizeof all / sizeof all[0];
  if (argc == 2 && !strcmp(argv[1], "list")) { for (int i = 0; i < n; i++) printf("%s %d\n", all[i].name, all[i].air.at ? 2 : 1); exit(0); }
  for (int i = 0; argc >= 4 && i < n; i++) if (!strcmp(argv[3], all[i].name)) S = &all[i];
  if (!S) { fprintf(stderr, "usage: oracle list | oracle <sim id> dut|peer <scenario> [log file]\n"); exit(2); }
  memcpy(ccm_cipher_bad, ccm_cipher, 31); ccm_cipher_bad[5] ^= 1;
  sim_id = argv[1];
  if (!strcmp(argv[2], "peer")) exit(peer(sim_id));
  bs_args_set_defaults(args);
  bs_args_parse_one_arg("-RealEncryption=1", args);
  bs_trace_register_cleanup_function(cleanup); bs_trace_register_time_function(nsi_hws_get_time);
  bs_random_init(0x1000);
  if (argc < 5 || !(out = fopen(argv[4], "w"))) { perror("log"); exit(2); }
}
void nsif_cpu0_pre_cmdline_hooks(void) { nsi_cpu_set_auto_start(0, true); }
void nsif_cpu0_pre_hw_init_hooks(void) { if (hwll_connect_to_phy(0, sim_id, "2G4")) exit(2); }

static bs_time_t t_step = TIME_NEVER, t_end = TIME_NEVER;
static int step_n;
static void do_step(void) {
  int n = step_n++; S->step(n);
  t_step = step_n < 2 && S->step_at[step_n] ? S->step_at[step_n] : TIME_NEVER; nsi_hws_find_next_event();
}
NSI_HW_EVENT(t_step, do_step, 10);
static void do_end(void) { /* the channel must reach this time too, or its record of the last packet is lost */
  dump(); fclose(out); out = NULL; hwll_sync_time_with_phy(S->end); nsi_exit(0);
}
NSI_HW_EVENT(t_end, do_end, 998);
void nsif_cpu0_boot(void) {
  t_end = S->end; if (S->step) t_step = S->step_at[0];
  S->setup(S); nsi_hws_find_next_event();
}
static void bye(void) { hwll_terminate_simulation(); }
NSI_TASK(bye, ON_EXIT_PRE, 500);

int nsi_get_errno_in_mid(void) { return 0; }
void nsi_vprint_warning(const char *f, va_list v) { vfprintf(stderr, f, v); }
void nsi_vprint_trace(const char *f, va_list v) { vfprintf(stdout, f, v); }
void nsi_vprint_error_and_exit(const char *f, va_list v) { vfprintf(stderr, f, v); nsi_exit(1); }
