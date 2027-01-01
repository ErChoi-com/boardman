/* SPDX-License-Identifier: Apache-2.0
 *
 * Memory of the nRF52840; the sections are in Nordic's nrf_common.ld.
 * The last two 4 KiB pages of flash hold the bonds (port/bond_store.c).
 */
SEARCH_DIR(.)
GROUP(-lgcc -lc)

MEMORY
{
  FLASH (rx)  : ORIGIN = 0x00000000, LENGTH = 0xFE000
  BONDS (r)   : ORIGIN = 0x000FE000, LENGTH = 0x2000
  RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 0x40000
}

__bonds_start = ORIGIN(BONDS);

INCLUDE "nrf_common.ld"
