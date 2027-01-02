/* SPDX-License-Identifier: Apache-2.0 */
#pragma once
int printk(const char *f, ...) __attribute__((format(printf, 1, 2)));
