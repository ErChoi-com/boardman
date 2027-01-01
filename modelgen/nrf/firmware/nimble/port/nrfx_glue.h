/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * What nrfx's register headers ask of the program around them.
 */
#ifndef NRFX_GLUE_H__
#define NRFX_GLUE_H__

#include <assert.h>

#define NRFX_ASSERT(expression)         assert(expression)
#define NRFX_STATIC_ASSERT(expression)  _Static_assert(expression, "nrfx")

#endif
