/* nothing of it is used on a PC */
#ifndef FAKE_FLASH_MAP_H
#define FAKE_FLASH_MAP_H
struct flash_area { int fa_size; };
#define FIXED_PARTITION_ID(x) 0
static inline int flash_area_open(int id, const struct flash_area **a) { return -1; }
static inline int flash_area_erase(const struct flash_area *a, int at, int size) { return 0; }
static inline void flash_area_close(const struct flash_area *a) { }
#endif
