/* SPDX-License-Identifier: Apache-2.0
 * Both programs of this test act out a text file, given as -script=: a line is "milliseconds what ...", in order. */
#ifndef SCRIPT_H
#define SCRIPT_H
#include <zephyr/kernel.h>
#include <stdlib.h>
#include <string.h>
#include "bs_types.h"
#include "bs_tracing.h"
#include "bs_cmd_line.h"
#include "bs_dynargs.h"
#include "posix_native_task.h"
#include "nsi_host_trampolines.h"

static char *script_file;
static char script_text[1 << 22], *script_at = script_text;

static void script_args(void)
{
	static bs_args_struct_t more[] = {
		{ .option = "script", .name = "file", .type = 's', .dest = (void *)&script_file, .descript = "what happens when" },
		ARG_TABLE_ENDMARKER,
	};

	bs_add_extra_dynargs(more);
}
NATIVE_TASK(script_args, PRE_BOOT_1, 100);

static void script_read(void)
{
	int f = nsi_host_open(script_file, 0);
	long n = 0, all = 0;

	while (f >= 0 && (n = nsi_host_read(f, script_text + all, sizeof(script_text) - 1 - all)) > 0) {
		all += n;
	}
	nsi_host_close(f);
}
NATIVE_TASK(script_read, PRE_BOOT_2, 100);

/* The next line's words, and its time; false at the end. Cuts the text as it goes. */
static bool script_line(uint32_t *ms, char *word[10])
{
	char *end = strchr(script_at, '\n');

	if (!end) {
		return false;
	}
	*end = 0;
	*ms = strtoul(script_at, &script_at, 10);
	for (int i = 0; i < 10; i++) {
		while (*script_at == ' ') {
			*script_at++ = 0;
		}
		word[i] = script_at;
		while (*script_at && *script_at != ' ') {
			script_at++;
		}
	}
	script_at = end + 1;
	return true;
}
#endif
