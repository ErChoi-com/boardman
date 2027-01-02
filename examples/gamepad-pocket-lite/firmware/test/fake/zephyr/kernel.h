/* SPDX-License-Identifier: Apache-2.0
 * As much of Zephyr as src/main.c uses, with a clock that test_main.c turns by hand. */
#pragma once
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/types.h>

#define BIT(n) (1u << (n))
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BUILD_ASSERT(x, ...) _Static_assert(x, "" __VA_ARGS__)
#define K_MSEC(ms) (ms)

struct k_timer { int period; };
#define K_TIMER_DEFINE(name, f, g) struct k_timer name
void k_timer_start(struct k_timer *t, int first, int period);
uint32_t k_timer_status_sync(struct k_timer *t);
uint32_t k_uptime_get_32(void);
void k_msleep(int ms);

struct k_spinlock { int unused; };
#define K_SPINLOCK(l) for (bool once = ((void)(l), true); once; once = false)
