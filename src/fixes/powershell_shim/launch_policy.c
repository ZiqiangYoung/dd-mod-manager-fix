/* Child-only Start-Process policy. Never change the shim's own environment. */
#include "launch_policy.h"
#include "../workshop_ready/protocol.h"
#include "../workshop_ready/profile.h"
#include <stdlib.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#else
#define _wcsicmp wcscasecmp
#define _wcsnicmp wcsncasecmp
#endif

static bool game_path(const wchar_t *file) {
    const wchar_t suffix[] = L"\\_windows\\win64\\Darkest.exe";
    size_t len = wcslen(file), n = wcslen(suffix);
    if (len < n)
        return false;
    wchar_t tail[sizeof(suffix) / sizeof(*suffix)];
    for (size_t i = 0; i <= n; ++i) {
        wchar_t c = file[len - n + i];
        tail[i] = c == L'/' ? L'\\' : c;
    }
    return !_wcsicmp(tail, suffix);
}

/* The runtime accepts an absolute drive path and the exact original argv value. */
static bool profile_path(const wchar_t *path) {
    return ((path[0] >= L'A' && path[0] <= L'Z') || (path[0] >= L'a' && path[0] <= L'z')) &&
           path[1] == L':' && (path[2] == L'\\' || path[2] == L'/') && path[3] &&
           !wcspbrk(path + 3, L"<>:\"|?*\r\n");
}

static const wchar_t *match_arguments(int argc, wchar_t **argv) {
    bool skip = false, slot = false;
    const wchar_t *profile = NULL;
    for (int i = 1; i < argc; ++i) {
        if (!_wcsicmp(argv[i], L"-skipfeflow"))
            skip = true;
        else if (!_wcsicmp(argv[i], L"-profile")) {
            if (slot || ++i == argc || !*argv[i] || *argv[i] == L'-' ||
                wcspbrk(argv[i], L" \t\r\n\\/:*?\"<>|") || !wcscmp(argv[i], L".") ||
                !wcscmp(argv[i], L".."))
                return NULL;
            slot = true;
        } else if (!_wcsicmp(argv[i], L"-mod_profile")) {
            if (profile || ++i == argc || !profile_path(argv[i]))
                return NULL;
            profile = argv[i];
        }
    }
    return skip && slot ? profile : NULL;
}

/* Double runs of backslashes only before a literal or closing quote. */
static bool quote_arg(wchar_t *line, size_t cap, size_t *used, const wchar_t *arg) {
    if (cap - *used < 3)
        return false;
    line[(*used)++] = L'"';
    size_t slashes = 0;
    for (;; ++arg) {
        if (*arg == L'\\') {
            ++slashes;
            continue;
        }
        if (!*arg || *arg == L'"')
            slashes = 2 * slashes + (*arg == L'"');
        if (slashes + 2 > cap - *used)
            return false;
        wmemset(line + *used, L'\\', slashes);
        *used += slashes;
        slashes = 0;
        line[(*used)++] = *arg ? *arg : L'"';
        if (!*arg)
            break;
    }
    line[*used] = 0;
    return true;
}

static bool without_skip(wchar_t *line, size_t cap, int argc, wchar_t **argv) {
    size_t used = 0;
    for (int i = 0; i < argc; ++i) {
        if (i && !_wcsicmp(argv[i], L"-skipfeflow"))
            continue;
        if (i)
            line[used++] = L' ';
        if (!quote_arg(line, cap, &used, argv[i]))
            return false;
    }
    return true;
}

typedef struct {
    const wchar_t *reason;
    size_t steam;
} Decision;

static Decision decide(const char *json, size_t size, const char *selector, size_t selector_size,
                       bool dll, bool conflict) {
    SteamMods *mods = malloc(sizeof(*mods));
    bool valid = mods && profile_parse(json, size, mods);
    size_t count = valid ? mods->count : 0;
    free(mods);
    if (!valid)
        return (Decision){L"unreadable or invalid -mod_profile", 0};
    if (!count)
        return (Decision){0};
    if (!selector_parse(selector, selector_size))
        return (Decision){L"unreadable or invalid active.json", 0};
    if (!dll)
        return (Decision){L"missing or non-regular runtime DLL", 0};
    if (conflict)
        return (Decision){L"existing SDL_DYNAMIC_API preserved", 0};
    return (Decision){NULL, count};
}

/* Preserve drive entries (=C:=...) and compare variable names without values. */
static size_t key_length(const wchar_t *entry) {
    const wchar_t *end = wcschr(entry + (*entry == L'='), L'=');
    return end ? (size_t)(end - entry) : wcslen(entry);
}

static int compare_keys(const void *a, const void *b) {
    const wchar_t *x = *(const wchar_t *const *)a, *y = *(const wchar_t *const *)b;
    size_t nx = key_length(x), ny = key_length(y);
#ifdef _WIN32
    return CompareStringOrdinal(x, (int)nx, y, (int)ny, TRUE) - CSTR_EQUAL;
#else
    int cmp = _wcsnicmp(x, y, nx < ny ? nx : ny);
    return cmp ? cmp : (nx > ny) - (nx < ny);
#endif
}

static bool variable(const wchar_t *entry, const wchar_t *name) {
    size_t len = wcslen(name);
    return !_wcsnicmp(entry, name, len) && entry[len] == L'=';
}

static bool api_conflict(const wchar_t *parent) {
    for (const wchar_t *p = parent; *p; p += wcslen(p) + 1)
        if (variable(p, WR_ENV_API) && p[wcslen(WR_ENV_API) + 1])
            return true;
    return false;
}

/* A NULL profile strips stale private variables on a menu-only launch. */
static wchar_t *child_environment(const wchar_t *parent, const wchar_t *profile) {
    size_t count = 0, units = 1;
    for (const wchar_t *p = parent; *p; p += wcslen(p) + 1)
        ++count;
    const wchar_t **entries = calloc(count + 4, sizeof(*entries));
    if (!entries)
        return NULL;
    count = 0;
    for (const wchar_t *p = parent; *p; p += wcslen(p) + 1) {
        if (variable(p, WR_ENV_INTENT) || variable(p, WR_ENV_VERSION) ||
            variable(p, WR_ENV_PROFILE) || (profile && variable(p, WR_ENV_API)))
            continue;
        entries[count++] = p;
    }
    wchar_t *value = NULL;
    if (profile) {
        size_t len = wcslen(WR_ENV_PROFILE L"=") + wcslen(profile) + 1;
        value = calloc(len, sizeof(*value));
        if (!value) {
            free(entries);
            return NULL;
        }
        wcscpy(value, WR_ENV_PROFILE L"=");
        wcscat(value, profile);
        entries[count++] = WR_ENV_API L"=" WR_DLL;
        entries[count++] = WR_ENV_VERSION L"=" WR_VERSION;
        entries[count++] = WR_ENV_INTENT L"=" WR_AUTOLOAD;
        entries[count++] = value;
    }
    qsort(entries, count, sizeof(*entries), compare_keys);
    for (size_t i = 0; i < count; ++i)
        units += wcslen(entries[i]) + 1;
    wchar_t *block = calloc(count ? units : 2, sizeof(*block));
    if (block) {
        wchar_t *out = block;
        for (size_t i = 0; i < count; ++i) {
            size_t len = wcslen(entries[i]) + 1;
            wmemcpy(out, entries[i], len);
            out += len;
        }
    }
    free(value);
    free(entries);
    return block;
}

#ifdef _WIN32
static bool regular(DWORD attributes) {
    return attributes != INVALID_FILE_ATTRIBUTES &&
           !(attributes &
             (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_DEVICE | FILE_ATTRIBUTE_REPARSE_POINT));
}

static char *read_json(const wchar_t *path, DWORD limit, size_t *size) {
    *size = 0;
    if (!regular(GetFileAttributesW(path)))
        return NULL;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                              FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return NULL;
    LARGE_INTEGER length;
    DWORD got;
    bool ok = GetFileType(file) == FILE_TYPE_DISK && GetFileSizeEx(file, &length) &&
              length.QuadPart > 0 && length.QuadPart <= limit;
    char *data = ok ? malloc(length.LowPart) : NULL;
    if (data && ReadFile(file, data, length.LowPart, &got, NULL) && got == length.LowPart)
        *size = got;
    else {
        free(data);
        data = NULL;
    }
    CloseHandle(file);
    return data;
}

bool prepare_launch(const wchar_t *file, const wchar_t *arguments, wchar_t *line, size_t capacity,
                    wchar_t **environment, void (*log_line)(const wchar_t *)) {
    /* Keep the raw ArgumentList and inherit the environment unless policy applies. */
    *environment = NULL;
    size_t used = 0;
    if (!quote_arg(line, capacity, &used, file))
        return false;
    if (*arguments) {
        if (wcslen(arguments) + 2 > capacity - used)
            return false;
        line[used++] = L' ';
        wcscpy(line + used, arguments);
    }
    if (!game_path(file))
        return true;
    if (GetFileAttributesW(WR_ACTIVE) == INVALID_FILE_ATTRIBUTES) {
        DWORD error = GetLastError();
        if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND)
            return true;
    }

    int argc;
    wchar_t **argv = CommandLineToArgvW(line, &argc);
    if (!argv)
        return false;
    const wchar_t *profile = match_arguments(argc, argv);
    if (!profile) {
        LocalFree(argv);
        return true;
    }
    size_t size, selector_size;
    char *json = read_json(profile, WR_MAX_FILE, &size);
    char *selector = read_json(WR_ACTIVE, WR_MAX_SELECTOR, &selector_size);
    wchar_t *parent = GetEnvironmentStringsW();
    Decision plan = decide(json, size, selector, selector_size, regular(GetFileAttributesW(WR_DLL)),
                           parent && api_conflict(parent));
    free(json);
    free(selector);
    bool ok = true;
    if (plan.steam || plan.reason) {
        ok = without_skip(line, capacity, argc, argv);
        if (ok && parent)
            *environment = child_environment(parent, plan.steam ? profile : NULL);
        wchar_t message[160];
        if (!ok)
            wcscpy(message, L"workshop-ready: cannot safely rebuild arguments");
        else if (plan.reason || !*environment)
            swprintf(message, 160, L"workshop-ready: auto-load disabled, %ls",
                     plan.reason ? plan.reason : L"cannot build child environment");
        else
            swprintf(message, 160, L"workshop-ready: protected launch, Steam mods=%zu", plan.steam);
        log_line(message);
    }
    if (parent)
        FreeEnvironmentStringsW(parent);
    LocalFree(argv);
    return ok;
}
#endif
