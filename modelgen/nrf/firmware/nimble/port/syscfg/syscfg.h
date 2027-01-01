/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * NimBLE's settings. Outside Mynewt there is no `newt` to make this file, so it
 * is put together from three layers; the first one that sets a value wins:
 *   1. this file,
 *   2. NimBLE's own defaults for ports (porting/nimble/include/syscfg/syscfg.h),
 *   3. the defaults of the controller, which 2. lacks (ll_defaults.h, generated).
 *
 * The build sets, per program: APP_CENTRAL or APP_PERIPHERAL, APP_BONDING (0/1)
 * and APP_FAST (1: LE 2M and 251-byte packets).
 */
#ifndef H_APP_SYSCFG_
#define H_APP_SYSCFG_

/* --- the chip ----------------------------------------------------------- */
#define MYNEWT_VAL_MCU_TARGET__nRF52840             1
#define MYNEWT_VAL_MCU_TARGET__nRF52811             0
#define MYNEWT_VAL_MCU_TARGET__nRF5340_NET          0
#define MYNEWT_VAL_MCU_HFCLK_SOURCE__HFXO           0
/* NimBLE's "timer 5" is RTC0: the link layer's 32768 Hz clock. */
#define MYNEWT_VAL_TIMER_0                          0
#define MYNEWT_VAL_TIMER_1                          0
#define MYNEWT_VAL_TIMER_2                          0
#define MYNEWT_VAL_TIMER_3                          0
#define MYNEWT_VAL_TIMER_4                          0
#define MYNEWT_VAL_TIMER_5                          1
#define MYNEWT_VAL_OS_CPUTIME_TIMER_NUM             5
#define MYNEWT_VAL_OS_CPUTIME_FREQ                  32768
#define MYNEWT_VAL_TRNG                             0
#define MYNEWT_VAL_SELFTEST                         0

/* --- host and controller on the same chip, joined by function calls ------ */
#define MYNEWT_VAL_BLE_TRANSPORT_LL__native         1
#define MYNEWT_VAL_BLE_TRANSPORT_LL__socket         0
#define MYNEWT_VAL_BLE_HCI_VS                       1   /* static address from FICR */
#define MYNEWT_VAL_BLE_TRANSPORT_RX_TASK_STACK_SIZE 0

/* --- roles -------------------------------------------------------------- */
#if APP_CENTRAL
#define MYNEWT_VAL_BLE_ROLE_CENTRAL                 1
#define MYNEWT_VAL_BLE_ROLE_OBSERVER                1
#define MYNEWT_VAL_BLE_ROLE_PERIPHERAL              0
#define MYNEWT_VAL_BLE_ROLE_BROADCASTER             0
#else
#define MYNEWT_VAL_BLE_ROLE_CENTRAL                 0
#define MYNEWT_VAL_BLE_ROLE_OBSERVER                0
#define MYNEWT_VAL_BLE_ROLE_PERIPHERAL              1
#define MYNEWT_VAL_BLE_ROLE_BROADCASTER             1
#endif
#define MYNEWT_VAL_BLE_MAX_CONNECTIONS              1

/* --- radio -------------------------------------------------------------- */
#define MYNEWT_VAL_BLE_LL_SCA                       50  /* ppm; the DK's crystal is 20 */
#define MYNEWT_VAL_BLE_LL_TX_PWR_DBM                0
/* Start the 32 MHz crystal this long (us) before each radio event and stop it
 * after. 0 keeps it running. */
#define MYNEWT_VAL_BLE_LL_RFMGMT_ENABLE_TIME        1500

#if APP_FAST
/* LE 2M and packets of up to 251 bytes, both asked for by this side as soon as
 * the link is up. */
#define MYNEWT_VAL_BLE_PHY_2M                       1
#define MYNEWT_VAL_BLE_PHY                          1
#define MYNEWT_VAL_BLE_LL_CONN_PHY_DEFAULT_PREF_MASK 0x02
#define MYNEWT_VAL_BLE_LL_CONN_PHY_PREFER_2M        1
#define MYNEWT_VAL_BLE_LL_CONN_PHY_INIT_UPDATE      1
#define MYNEWT_VAL_BLE_LL_CFG_FEAT_DATA_LEN_EXT     1
#define MYNEWT_VAL_BLE_LL_CONN_INIT_MAX_TX_BYTES    251
#else
/* LE 1M and 27-byte packets only. */
#define MYNEWT_VAL_BLE_PHY_2M                       0
#define MYNEWT_VAL_BLE_PHY                          0
#define MYNEWT_VAL_BLE_LL_PHY                       0
#define MYNEWT_VAL_BLE_LL_CFG_FEAT_DATA_LEN_EXT     0
#endif

/* --- pairing: LE Secure Connections, Just Works -------------------------- */
#define MYNEWT_VAL_BLE_SM_SC                        1
#define MYNEWT_VAL_BLE_SM_LEGACY                    0   /* 1 to let Bluetooth 4.0/4.1 hosts pair */
#define MYNEWT_VAL_BLE_SM_MITM                      0
#define MYNEWT_VAL_BLE_SM_BONDING                   APP_BONDING
#if APP_BONDING
#define MYNEWT_VAL_BLE_SM_OUR_KEY_DIST              1   /* no identity key: our address never changes */
#define MYNEWT_VAL_BLE_SM_THEIR_KEY_DIST            3   /* the identity key of phones, whose address does */
#endif
#define MYNEWT_VAL_BLE_STORE_CONFIG_PERSIST         APP_BONDING
#define MYNEWT_VAL_BLE_STORE_MAX_BONDS              3
#define MYNEWT_VAL_BLE_STORE_MAX_CCCDS              8

/* --- the host ----------------------------------------------------------- */
#define MYNEWT_VAL_BLE_ATT_PREFERRED_MTU            247
#define MYNEWT_VAL_BLE_SVC_GAP_DEVICE_NAME          "NimBLE"
#define MYNEWT_VAL_MSYS_1_BLOCK_COUNT               16
#ifndef MYNEWT_VAL_BLE_HS_LOG_LVL       /* 0 debug, 1 info, 2 warnings, 3 errors */
#define MYNEWT_VAL_BLE_HS_LOG_LVL                   2
#endif

#include_next "syscfg/syscfg.h"
#include "ll_defaults.h"

#endif /* H_APP_SYSCFG_ */
