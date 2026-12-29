/* What the flight controller decides, with no register in it: it is compiled for the PC as well, to be tested there. */
#ifndef LOGIC_H
#define LOGIC_H
#include <stdint.h>
#include <stdbool.h>

#define PULSE_OFF 1000          /* us: an ESC's motor-off pulse */
#define PULSE_IDLE 1070         /* us: the slowest an armed motor turns */
#define PULSE_MAX 2000

typedef struct { uint16_t ch[16]; bool lost, failsafe; } rc_t;
typedef struct { uint8_t buf[25]; unsigned n; bool skip; } sbus_t;
typedef struct { float i[3], last[3]; bool armed, seen_off; } ctl_t;
typedef struct { bool on; unsigned low; } bec_t;

bool sbus_byte(sbus_t *s, uint8_t b, bool rested, bool bad, rc_t *out);  /* true when a whole frame has come in; rested: the line was quiet before b */
void imu_axes(const int16_t raw[3], const int8_t map[3], float scale, float out[3]);
void control(ctl_t *c, const rc_t *rc, bool rc_ok, const float gyro_dps[3], float dt, uint16_t pulse[4]);
bool bec10(bec_t *b, uint32_t vbat_mv, bool armed);             /* ten times a second: the 10 V supply needs a 4-cell battery to hold */
#endif
