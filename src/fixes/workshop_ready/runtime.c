#include "runtime.h"
#include <stdlib.h>
#include <string.h>

bool runtime_begin(Runtime *r) {
    if (r->phase != DISABLED)
        return false;
    r->phase = BOOTSTRAP;
    return true;
}

bool runtime_arm(Runtime *r, const SteamMods *required) {
    if (r->phase != BOOTSTRAP || !required || !required->count || required->count > WR_MAX_MODS)
        return false;
    r->required = required;
    r->phase = ARMED;
    return true;
}

Action runtime_abort(Runtime *r, Reason reason) {
    if (r->phase != ABORTING) {
        r->phase = ABORTING;
        r->reason = reason;
    }
    return CANCEL;
}

Action runtime_step(Runtime *r, int current, int next, uint64_t now, bool steam_ready) {
    switch (r->phase) {
    case DISABLED:
    case BOOTSTRAP:
    case RELEASED:
        return PASS;
    case ARMED:
        if (current != 21 || next != 1)
            return PASS;
        r->phase = WAITING_WORKSHOP;
        r->start = r->last_log = now;
        break;
    case WAITING_WORKSHOP:
        if (current != 21 || next != 1 || now < r->last_log)
            return runtime_abort(r, BAD_STATE);
        if (now - r->start >= WR_TIMEOUT_MS)
            return runtime_abort(r, TIMEOUT);
        break;
    case VALIDATING:
    case ABORTING:
        return runtime_abort(r, BAD_STATE);
    }
    if (steam_ready) {
        r->phase = VALIDATING;
        return READ_LIST;
    }
    if (now - r->last_log >= WR_LOG_MS) {
        r->last_log = now;
        return LOG_WAIT;
    }
    return HOLD;
}

static int compare_names(const void *a, const void *b) {
    return strcmp(*(const char *const *)a, *(const char *const *)b);
}

Action runtime_validate(Runtime *r, const SteamMods *available) {
    if (r->phase == RELEASED)
        return PASS;
    if (r->phase != VALIDATING)
        return runtime_abort(r, BAD_STATE);
    if (!available || available->count > WR_MAX_MODS)
        return runtime_abort(r, BAD_LIST);
    /* Bound work on the transition thread without sorting the game's list. */
    const char *index[WR_MAX_MODS];
    for (size_t i = 0; i < available->count; ++i)
        index[i] = available->names[i];
    qsort(index, available->count, sizeof(*index), compare_names);
    for (size_t i = 0; i < r->required->count; ++i) {
        const char *name = r->required->names[i];
        if (!bsearch(&name, index, available->count, sizeof(*index), compare_names)) {
            r->missing = name;
            return runtime_abort(r, MISSING_MOD);
        }
    }
    r->phase = RELEASED;
    return PASS;
}
