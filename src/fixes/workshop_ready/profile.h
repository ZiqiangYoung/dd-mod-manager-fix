#pragma once
#include <stdbool.h>
#include <stddef.h>

enum { WR_MAX_FILE = 1024 * 1024, WR_MAX_MODS = 4096, WR_NAME_CAP = 128 };

typedef struct {
    size_t count;
    char names[WR_MAX_MODS][WR_NAME_CAP];
} SteamMods;

/* Caller owns the (large) output buffer. No partial results on failure. */
bool profile_parse(const char *data, size_t size, SteamMods *out);

/* Only the two fields in the v1 prefix selector are allowed. */
enum { WR_MAX_SELECTOR = 4096 };
bool selector_parse(const char *data, size_t size);
