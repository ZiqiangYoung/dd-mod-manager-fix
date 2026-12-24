#pragma once
#include "profile.h"
#include <stdint.h>

enum { WR_TIMEOUT_MS = 15000, WR_LOG_MS = 2000 };
typedef enum { DISABLED, BOOTSTRAP, ARMED, WAITING_WORKSHOP, VALIDATING, RELEASED, ABORTING } Phase;

typedef enum { PASS, HOLD, LOG_WAIT, READ_LIST, CANCEL } Action;
typedef enum { NO_ERROR_YET, TIMEOUT, MISSING_MOD, BAD_STATE, BAD_LIST } Reason;

typedef struct {
    Phase phase;
    Reason reason;
    uint64_t start, last_log;
    const SteamMods *required;
    const char *missing;
} Runtime;

/* Zero-initialize once per process. required stays alive until release/abort. */
bool runtime_begin(Runtime *r);
bool runtime_arm(Runtime *r, const SteamMods *required);
Action runtime_step(Runtime *r, int current, int next, uint64_t now, bool steam_ready);
/* Call synchronously only on READ_LIST. NULL indicates an unreadable list. */
Action runtime_validate(Runtime *r, const SteamMods *available);
Action runtime_abort(Runtime *r, Reason reason);
