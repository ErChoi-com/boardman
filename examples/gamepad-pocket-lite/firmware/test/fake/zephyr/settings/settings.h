/* SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include <zephyr/kernel.h>
typedef ssize_t (*settings_read_cb)(void *arg, void *to, size_t len);
typedef int (*settings_load)(const char *key, size_t len, settings_read_cb read, void *arg);
#define SETTINGS_STATIC_HANDLER_DEFINE(name, tree, get, set, commit, export) settings_load fake_handler = set
int settings_subsys_init(void);
int settings_load_subtree(const char *tree);
int settings_save_one(const char *key, const void *value, size_t len);
