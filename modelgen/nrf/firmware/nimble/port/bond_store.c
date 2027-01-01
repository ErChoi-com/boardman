/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Keeps NimBLE's bonds in the last two 4 KiB pages of flash, through NVMC.
 *
 * NimBLE's own store (nimble/host/store/config) holds the bonds in RAM and calls
 * ble_store_config_persist_*() after each change. Those functions are here; in
 * Mynewt they write to sys/config.
 *
 * Layout: one page is in use at a time. It starts with a magic word and a
 * sequence number, then records follow, each appended after the last:
 *     word 0      kind (upper half) and length in bytes (lower half)
 *     words       the whole table of that kind, padded to a word
 *     last word   CRC-32 over the above, written last
 * The newest good record of a kind counts. A record cut short by a reset has a
 * bad CRC and is passed over. When a page is full, the newest tables go to the
 * other page, whose magic word is written last of all.
 */
#include <assert.h>
#include <string.h>
#include "nrf.h"
#include "FreeRTOS.h"
#include "task.h"
#include "host/ble_hs.h"
#include "store/config/ble_store_config.h"
#include "ble_store_config_priv.h"
#include "console/console.h"
#include "app.h"

#if MYNEWT_VAL(BLE_STORE_CONFIG_PERSIST)

#define PAGE_SIZE       4096u
#define PAGE_WORDS      (PAGE_SIZE / 4)
#define MAGIC           0x31444E42u         /* "BND1" */
#define BLANK           0xFFFFFFFFu
#define DATA_START      2u                  /* words of page header */

#define KIND_OUR_SEC    1
#define KIND_PEER_SEC   2
#define KIND_CCCD       3

extern const uint32_t __bonds_start[];      /* nrf52840.ld */

static const uint32_t *s_page;              /* the page in use, or NULL: RAM only */
static uint32_t s_used;                     /* its first free word */

static const struct {
    uint16_t kind;
    void *table;
    int *count;
    uint16_t size;
    uint16_t max;
} s_tables[] = {
    { KIND_OUR_SEC, ble_store_config_our_secs, &ble_store_config_num_our_secs,
      sizeof ble_store_config_our_secs[0], MYNEWT_VAL(BLE_STORE_MAX_BONDS) },
    { KIND_PEER_SEC, ble_store_config_peer_secs, &ble_store_config_num_peer_secs,
      sizeof ble_store_config_peer_secs[0], MYNEWT_VAL(BLE_STORE_MAX_BONDS) },
    { KIND_CCCD, ble_store_config_cccds, &ble_store_config_num_cccds,
      sizeof ble_store_config_cccds[0], MYNEWT_VAL(BLE_STORE_MAX_CCCDS) },
};
#define NUM_TABLES      (sizeof s_tables / sizeof s_tables[0])

/* --- flash --------------------------------------------------------------- */

static void
flash_wait(void)
{
    while (NRF_NVMC->READY == NVMC_READY_READY_Busy) {
    }
}

static void
flash_mode(uint32_t mode)
{
    NRF_NVMC->CONFIG = mode;
    __DSB();
    flash_wait();
}

/* Write one word (41 us, during which the CPU stands still). */
static void
flash_word(const uint32_t *at, uint32_t value)
{
    flash_mode(NVMC_CONFIG_WEN_Wen);
    *(volatile uint32_t *)at = value;
    flash_wait();
    flash_mode(NVMC_CONFIG_WEN_Ren);
}

/* Erase a page. That takes 85 ms and stops the CPU, which would break the
 * timing of a connection, so once the radio runs it is done in slices of 1 ms. */
static void
flash_erase(const uint32_t *page, bool in_slices)
{
    int i;

    if (!in_slices) {
        flash_mode(NVMC_CONFIG_WEN_Een);
        NRF_NVMC->ERASEPAGE = (uint32_t)page;
        flash_wait();
        flash_mode(NVMC_CONFIG_WEN_Ren);
        return;
    }
    NRF_NVMC->ERASEPAGEPARTIALCFG = 1;
    for (i = 0; i < 90; i++) {
        flash_mode(NVMC_CONFIG_WEN_Een);
        NRF_NVMC->ERASEPAGEPARTIAL = (uint32_t)page;
        flash_wait();
        flash_mode(NVMC_CONFIG_WEN_Ren);
        vTaskDelay(1);
    }
}

static bool
page_blank(const uint32_t *page)
{
    uint32_t i;

    for (i = 0; i < PAGE_WORDS; i++) {
        if (page[i] != BLANK) {
            return false;
        }
    }
    return true;
}

/* --- records ------------------------------------------------------------- */

static uint32_t
crc32(uint32_t crc, const void *data, size_t len)
{
    const uint8_t *p = data;
    int i;

    crc = ~crc;
    while (len--) {
        crc ^= *p++;
        for (i = 0; i < 8; i++) {
            crc = (crc >> 1) ^ (0xEDB88320u & -(crc & 1));
        }
    }
    return ~crc;
}

static uint32_t
record_words(uint32_t head)
{
    return 2 + ((head & 0xFFFF) + 3) / 4;
}

/* Append the current table t to page; 0, or -1 if it does not fit. */
static int
append(const uint32_t *page, uint32_t *used, unsigned t)
{
    uint32_t len = (uint32_t)*s_tables[t].count * s_tables[t].size;
    uint32_t head = (uint32_t)s_tables[t].kind << 16 | len;
    const uint8_t *src = s_tables[t].table;
    uint32_t crc = crc32(0, &head, 4);
    uint32_t at = *used;
    uint32_t i;

    if (at + record_words(head) > PAGE_WORDS) {
        return -1;
    }
    flash_word(&page[at++], head);
    for (i = 0; i < len; i += 4) {
        uint32_t w = BLANK;

        memcpy(&w, src + i, len - i < 4 ? len - i : 4);
        crc = crc32(crc, &w, 4);
        flash_word(&page[at++], w);
    }
    flash_word(&page[at++], crc);
    *used = at;
    return page[at - 1] == crc ? 0 : -1;
}

/* Read a page's records into NimBLE's tables; returns the first free word. */
static uint32_t
load(const uint32_t *page)
{
    uint32_t at = DATA_START;
    unsigned t;

    while (at < PAGE_WORDS && page[at] != BLANK) {
        uint32_t head = page[at];
        uint32_t words = record_words(head);
        uint32_t len = head & 0xFFFF;

        if (at + words > PAGE_WORDS) {
            return PAGE_WORDS;          /* damaged; the page will be replaced */
        }
        if (crc32(0, &page[at], 4 * (words - 1)) == page[at + words - 1]) {
            for (t = 0; t < NUM_TABLES; t++) {
                if (s_tables[t].kind == head >> 16 &&
                    len % s_tables[t].size == 0 &&
                    len / s_tables[t].size <= s_tables[t].max) {
                    memcpy(s_tables[t].table, &page[at + 1], len);
                    *s_tables[t].count = len / s_tables[t].size;
                }
            }
        }
        at += words;
    }
    return at;
}

/* Start the other page with the current tables, and use that from now on. */
static int
change_page(bool running)
{
    const uint32_t *page = __bonds_start;
    uint32_t seq = 1;
    uint32_t used = DATA_START;
    unsigned t;

    if (s_page != NULL) {
        seq = s_page[1] + 1;
        if (s_page == page) {
            page += PAGE_WORDS;
        }
    }
    if (!page_blank(page)) {
        flash_erase(page, running);
        if (!page_blank(page)) {
            goto fail;
        }
    }
    flash_word(&page[1], seq);
    for (t = 0; t < NUM_TABLES; t++) {
        if (*s_tables[t].count > 0 && append(page, &used, t) != 0) {
            goto fail;
        }
    }
    flash_word(&page[0], MAGIC);
    if (page[0] != MAGIC) {
        goto fail;
    }
    s_page = page;
    s_used = used;
    return 0;

fail:
    s_page = NULL;
    console_printf("bonds: flash at 0x%08lx does not take writes, kept in RAM only\r\n",
                   (unsigned long)(uintptr_t)page);
    return BLE_HS_ESTORE_FAIL;
}

static int
persist(unsigned t)
{
    int rc;

    if (s_page == NULL) {
        return BLE_HS_ESTORE_FAIL;
    }
    rc = append(s_page, &s_used, t);
    if (rc != 0) {
        rc = change_page(true);
    }
    if (rc == 0 && s_tables[t].kind != KIND_CCCD) {
        console_printf("bonds: saved %s keys, %d peer(s)\r\n",
                       s_tables[t].kind == KIND_OUR_SEC ? "our" : "peer",
                       *s_tables[t].count);
    }
    return rc;
}

/* --- called by ble_store_config.c ---------------------------------------- */

int
ble_store_config_persist_our_secs(void)
{
    return persist(0);
}

int
ble_store_config_persist_peer_secs(void)
{
    return persist(1);
}

int
ble_store_config_persist_cccds(void)
{
    return persist(2);
}

void
ble_store_config_conf_init(void)
{
    const uint32_t *a = __bonds_start;
    const uint32_t *b = __bonds_start + PAGE_WORDS;
    bool a_ok = a[0] == MAGIC;
    bool b_ok = b[0] == MAGIC;

    if (a_ok && (!b_ok || (int32_t)(a[1] - b[1]) > 0)) {
        s_page = a;
    } else if (b_ok) {
        s_page = b;
    }
    if (s_page != NULL) {
        s_used = load(s_page);
    }
    /* Tidy up now, when no connection can suffer, rather than later. */
    if (s_page == NULL || s_used > PAGE_WORDS / 2) {
        change_page(false);
    }
}

#endif /* BLE_STORE_CONFIG_PERSIST */

/* --- called by the programs ---------------------------------------------- */

void ble_store_config_init(void);

void
bond_store_init(void)
{
    /* NimBLE refuses to pair without a store, so a program that doesn't bond
     * has one as well; it then lives in RAM and stays empty. */
    ble_store_config_init();
    ble_hs_cfg.store_status_cb = ble_store_util_status_rr;
#if MYNEWT_VAL(BLE_STORE_CONFIG_PERSIST)
    console_printf("bonds: %d peer(s) in flash\r\n", bond_store_count());
#endif
}

int
bond_store_count(void)
{
    return ble_store_config_num_peer_secs;
}

void
bond_store_forget_all(void)
{
    ble_store_clear();
}
