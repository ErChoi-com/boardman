/* What is where on this board. */
#ifndef BOARD_H
#define BOARD_H
#include "regs.h"
typedef struct { spi_t *bus; gpio_t *cs_port; uint8_t cs, id; int8_t map[3]; } imu_t;
/* map: the sensor's axes for the board's nose, left and up, as the chips lie on it (seen from above with the USB socket at the left, the nose is away from you) */
#define IMU1 {SPI1, GPIOA, 4, 0x6C, {1, 2, 3}}          /* U8 LSM6DSO */
#define IMU2 {SPI2, GPIOB, 12, 0x6B, {-1, -2, 3}}         /* U9 ISM330DHCX */
#define INA228 0x40u                                    /* U1, A0 and A1 at ground */
#define LPS22DF 0x5Cu                                   /* U10, SA0 at ground */
#endif
