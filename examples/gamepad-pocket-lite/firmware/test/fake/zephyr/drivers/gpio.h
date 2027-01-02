/* SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include <zephyr/kernel.h>
struct gpio_dt_spec { int number; };
#define GPIO_INPUT 1
int gpio_pin_configure_dt(const struct gpio_dt_spec *p, int flags);
int gpio_pin_get_dt(const struct gpio_dt_spec *p); /* p->number is an enum button */
/* the same buttons, in the same order, as pins_to_overlay.py gives them: those with a pin of their own */
#define OWN_PINS 0, 1, 2, 3, 4, 5, 8, 11, 12, 13, 14
#define DT_PATH(x) x
#define DT_PROP(node, prop) { OWN_PINS }
#define DT_FOREACH_PROP_ELEM(node, prop, f) { 0 }, { 1 }, { 2 }, { 3 }, { 4 }, { 5 }, { 8 }, { 11 }, { 12 }, { 13 }, { 14 }
