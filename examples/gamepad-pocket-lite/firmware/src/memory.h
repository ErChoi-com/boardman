/* SPDX-License-Identifier: Apache-2.0
 * Gets the gamepad's piece of flash ready. Under a real load of power cuts about one in ten thousand leaves it in a state that Zephyr's store
 * (NVS) refuses for ever (test/flash finds it). Then start with an empty one: it has to be paired again, but it remembers again too. */
#ifndef MEMORY_H
#define MEMORY_H
#include <zephyr/settings/settings.h>
#include <zephyr/storage/flash_map.h>

static inline int memory_start(void)
{
	const struct flash_area *a;
	int err = settings_subsys_init();

	if (err && !flash_area_open(FIXED_PARTITION_ID(storage_partition), &a)) {
		err = flash_area_erase(a, 0, a->fa_size);
		flash_area_close(a);
		err = err ? err : settings_subsys_init();
	}
	return err;
}
#endif
