/* SPDX-License-Identifier: Apache-2.0
 * Saves like the gamepad's into Zephyr's own settings and NVS, on Zephyr's pretended flash. The power goes away after STOP writes or erasures, in the middle
 * of one. run.py starts this again and again on the same flash and looks whether every value is the old one or the new one. */
#include <zephyr/kernel.h>
#include <zephyr/drivers/flash.h>
#include <zephyr/settings/settings.h>
#include <zephyr/storage/flash_map.h>
#include "../../../src/memory.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>

static const struct { const char *key; int len; } item[] = {
	{ "pad/mode", 2 }, { "pad/cal", 44 }, { "pad/keys", 18 }, { "bt/id", 12 }, { "bt/irk", 32 }, { "bt/hash", 16 },
	{ "bt/keys/c0000000000010", 78 }, { "bt/keys/c0000000000020", 78 }, { "bt/keys/c0000000000030", 78 }, { "bt/keys/c0000000000040", 78 },
	{ "bt/keys/c0000000000050", 78 }, { "bt/keys/c0000000000060", 78 }, { "bt/keys/c0000000000070", 78 }, { "bt/keys/c0000000000080", 78 },
	{ "bt/ccc/c0000000000010", 8 }, { "bt/ccc/c0000000000020", 8 }, { "bt/ccc/c0000000000030", 8 }, { "bt/sc/c0000000000010", 4 },
};
static int value[ARRAY_SIZE(item)]; /* what number each holds, 0: nothing */

static void fill(uint8_t *b, int len, unsigned int n) { b[0] = n, b[1] = n >> 8; for (int i = 2; i < len; i++) b[i] = (n * 2654435761u >> (i % 4 * 8)) + i * n; }

static int load(const char *key, size_t len, settings_read_cb read, void *arg, void *p)
{
	for (int i = 0; i < ARRAY_SIZE(item); i++) {
		uint8_t b[100], want[100];

		if (strcmp(key, item[i].key)) continue;
		ssize_t got = read(arg, b, sizeof(b));

		value[i] = b[0] | b[1] << 8;
		fill(want, item[i].len, value[i]);
		if (got != item[i].len || len != got || memcmp(b, want, got)) value[i] = -1;
		return 0;
	}
	printf("STRANGE %s\n", key);
	return 0;
}

static struct flash_driver_api *api, was;
static long left;
static void gone(void) { printf("GONE\n"); fflush(stdout); _exit(0); }
static int my_write(const struct device *d, off_t at, const void *from, size_t len)
{
	if (!--left) { was.write(d, at, from, rand() % (len / 4 + 1) * 4); gone(); }
	return was.write(d, at, from, len);
}
static int my_erase(const struct device *d, off_t at, size_t len)
{
	if (!--left) { if (rand() % 2) was.erase(d, at, len); gone(); }
	return was.erase(d, at, len);
}

int main(void)
{
	const struct device *d = FIXED_PARTITION_DEVICE(storage_partition);

	srand(atoi(getenv("SEED")));
	left = atol(getenv("STOP"));
	setvbuf(stdout, NULL, _IOLBF, 0);
	api = (struct flash_driver_api *)d->api, was = *api;
	uintptr_t page = (uintptr_t)api & ~4095ul;
	mprotect((void *)page, 8192, PROT_READ | PROT_WRITE | PROT_EXEC);
	api->write = my_write, api->erase = my_erase;
	if (getenv("JUNK")) {
		static uint8_t junk[0x8000];

		for (int i = 0; i < sizeof(junk); i++) junk[i] = getenv("JUNK")[0] == '0' ? 0 : rand();
		was.erase(d, FIXED_PARTITION_OFFSET(storage_partition), sizeof(junk));
		was.write(d, FIXED_PARTITION_OFFSET(storage_partition), junk, sizeof(junk));
	}
	printf("INIT %d\n", memory_start());
	printf("LOADED %d\n", settings_load_subtree_direct(NULL, load, NULL));
	for (int i = 0; i < ARRAY_SIZE(item); i++) printf("HAS %d %d\n", i, value[i]);
	for (int k = 0; k < atoi(getenv("SAVES")); k++) {
		uint8_t b[100];
		int i = rand() % ARRAY_SIZE(item), n = rand() % 8 ? 1 + rand() % 60000 : 0;

		printf("BEGIN %d %d\n", i, n);
		if (n) fill(b, item[i].len, n);
		int err = n ? settings_save_one(item[i].key, b, item[i].len) : settings_delete(item[i].key);

		printf(err ? "FAIL %d %d %d\n" : "DONE %d %d\n", i, n, err);
	}
	gone();
	return 0;
}
