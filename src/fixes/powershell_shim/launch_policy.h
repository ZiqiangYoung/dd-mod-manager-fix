#pragma once
#include <stdbool.h>
#include <wchar.h>

/* The caller owns line and frees the optional child environment with free().
 * A false return means the command line could not be built safely. */
bool prepare_launch(const wchar_t *file, const wchar_t *arguments, wchar_t *line, size_t capacity,
                    wchar_t **environment, void (*log_line)(const wchar_t *));
