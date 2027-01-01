/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * What a program in src/ supplies (app_*) and what port/ offers it.
 */
#ifndef H_APP_
#define H_APP_

#include <stdbool.h>
#include <stdint.h>
#include "nimble/ble.h"
#include "nimble/nimble_port.h"

/* Called once, before the radio runs: register services, set ble_hs_cfg. */
void app_init(void);
/* Called when host and controller are ready; own_addr_type is the address type
 * to advertise, scan or connect with. */
void app_ready(uint8_t own_addr_type);

/* "AA:BB:CC:DD:EE:FF", in one of four rotating buffers. */
const char *addr_str(const ble_addr_t *addr);

/* The lines all programs print in the same words. */
void print_connected(uint16_t conn_handle);
void print_encryption(uint16_t conn_handle, int status);
void print_disconnected(int reason);

/* port/board.c */
void board_init(void);

/* port/bond_store.c: NimBLE's bond store, kept in flash. */
void bond_store_init(void);
int bond_store_count(void);
void bond_store_forget_all(void);

#endif
