/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * NimBLE's messages go to the console. This takes the place of the file of the
 * same name in porting/npl/freertos, which prints every message whatever
 * BLE_HS_LOG_LVL says.
 */
#ifndef _NIMBLE_NPL_OS_LOG_H_
#define _NIMBLE_NPL_OS_LOG_H_

#include <stdarg.h>
#include "syscfg/syscfg.h"

int console_vprintf(const char *fmt, va_list ap);

enum { APP_LOG_DEBUG, APP_LOG_INFO, APP_LOG_WARN, APP_LOG_ERROR, APP_LOG_CRITICAL };

#define BLE_NPL_LOG_IMPL(lvl)                                               \
    static inline void                                                      \
    _BLE_NPL_LOG_CAT(BLE_NPL_LOG_MODULE,                                    \
                     _BLE_NPL_LOG_CAT(_, lvl))(const char *fmt, ...)        \
    {                                                                       \
        if (APP_LOG_ ## lvl >= MYNEWT_VAL(BLE_HS_LOG_LVL)) {                \
            va_list ap;                                                     \
            va_start(ap, fmt);                                              \
            console_vprintf(fmt, ap);                                       \
            va_end(ap);                                                     \
        }                                                                   \
    }

#endif
