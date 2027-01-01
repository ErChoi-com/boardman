/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Starts FreeRTOS and NimBLE, then hands over to the program in src/.
 *
 * Tasks: "ll" (NimBLE's link layer, highest priority), FreeRTOS's timer task,
 * and "host" (NimBLE's host). Everything in src/ runs in "host": NimBLE's
 * events and timers (ble_npl_callout) on its queue are handled one at a time.
 */
#include <assert.h>
#include <stdio.h>
#include "nrf.h"
#include "FreeRTOS.h"
#include "task.h"
#include "nimble/nimble_port.h"
#include "host/ble_hs.h"
#include "host/util/util.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"
#include "console/console.h"
#include "app.h"

#define LL_STACK_WORDS      512
#define HOST_STACK_WORDS    1024    /* about 350 used, pairing included */

const char *
addr_str(const ble_addr_t *addr)
{
    static char buf[4][18];
    static unsigned next;
    char *s = buf[next++ % 4];
    const uint8_t *v = addr->val;

    snprintf(s, sizeof buf[0], "%02X:%02X:%02X:%02X:%02X:%02X",
             v[5], v[4], v[3], v[2], v[1], v[0]);
    return s;
}

void
print_connected(uint16_t conn_handle)
{
    struct ble_gap_conn_desc d;

    if (ble_gap_conn_find(conn_handle, &d) != 0) {
        return;
    }
    /* Interval in hundredths of a millisecond: units of 1.25 ms. */
    console_printf("connected peer=%s type=%s interval=%u.%02ums latency=%u timeout=%ums\r\n",
                   addr_str(&d.peer_ota_addr),
                   d.peer_ota_addr.type == BLE_ADDR_PUBLIC ? "public" : "random",
                   d.conn_itvl * 125 / 100, d.conn_itvl * 125 % 100,
                   d.conn_latency, d.supervision_timeout * 10);
}

void
print_encryption(uint16_t conn_handle, int status)
{
    struct ble_gap_conn_desc d;

    if (status != 0) {
        console_printf("encryption failed status=%d\r\n", status);
        return;
    }
    if (ble_gap_conn_find(conn_handle, &d) != 0) {
        return;
    }
    console_printf("encryption on=%u bonded=%u authenticated=%u key=%u\r\n",
                   d.sec_state.encrypted, d.sec_state.bonded,
                   d.sec_state.authenticated, d.sec_state.key_size);
}

void
print_disconnected(int reason)
{
    /* NimBLE adds 0x200 to the reason codes of the Core Specification. */
    if (reason >= BLE_HS_ERR_HCI_BASE && reason < BLE_HS_ERR_HCI_BASE + 0x100) {
        console_printf("disconnected reason=0x%02x\r\n", reason - BLE_HS_ERR_HCI_BASE);
    } else {
        console_printf("disconnected host_error=%d\r\n", reason);
    }
}

static void
on_reset(int reason)
{
    console_printf("host reset reason=%d\r\n", reason);
}

static void
on_sync(void)
{
    uint8_t own_addr_type;
    ble_addr_t addr = { 0 };
    int rc;

    /* The chip's own address, from FICR: public if it has one, else the random
     * static one Nordic programs into every chip. */
    rc = ble_hs_util_ensure_addr(0);
    assert(rc == 0);
    rc = ble_hs_id_infer_auto(0, &own_addr_type);
    assert(rc == 0);
    ble_hs_id_copy_addr(own_addr_type, addr.val, NULL);
    console_printf("address %s type=%s\r\n", addr_str(&addr),
                   own_addr_type == BLE_OWN_ADDR_PUBLIC ? "public" : "random");
    app_ready(own_addr_type);
}

static void
host_task(void *arg)
{
    (void)arg;

    nimble_port_init();

    ble_hs_cfg.reset_cb = on_reset;
    ble_hs_cfg.sync_cb = on_sync;
    ble_hs_cfg.sm_io_cap = BLE_HS_IO_NO_INPUT_OUTPUT;   /* Just Works */
    bond_store_init();
    ble_svc_gap_init();
    ble_svc_gatt_init();
    app_init();

    xTaskCreate(nimble_port_ll_task_func, "ll", LL_STACK_WORDS, NULL,
                configMAX_PRIORITIES - 1, NULL);
    nimble_port_run();
}

int
main(void)
{
    console_init();
    console_printf("\r\n%s, NimBLE 1.11.0+, nRF52840\r\n", APP_NAME);
    board_init();
    xTaskCreate(host_task, "host", HOST_STACK_WORDS, NULL, 2, NULL);
    vTaskStartScheduler();
    return 0;
}
