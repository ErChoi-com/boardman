/* SPDX-License-Identifier: Apache-2.0 */
#ifndef MOTION_H
#define MOTION_H
#include "report.h"

bool motion_start(void); /* false: no sensor answers */
void motion_stop(void);
bool motion_read(struct motion *m); /* false: nothing new */
#endif
