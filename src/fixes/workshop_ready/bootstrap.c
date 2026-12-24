#include "game.h"
#include "protocol.h"
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <wchar.h>

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID reserved) {
    (void)instance;
    (void)reason;
    (void)reserved;
    return TRUE;
}

static BOOL env_is(const wchar_t *key, const wchar_t *value) {
    wchar_t buf[64];
    DWORD n = GetEnvironmentVariableW(key, buf, 64);
    return n && n < 64 && !wcscmp(buf, value);
}

void wr_log(const char *format, ...) {
    wchar_t path[32768];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", path, 32768);
    if (n < 3 || n >= 32768 - 100 || path[1] != ':' || path[2] != '\\')
        return;
    wcscat(path, WR_LOG_DIR);
    CreateDirectoryW(path, NULL);
    wcscat(path, WR_LOG_FILE);
    HANDLE file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                              OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return;
    char line[512];
    int prefix =
        snprintf(line, sizeof(line), "[%llu] pid=%lu ", GetTickCount64(), GetCurrentProcessId());
    va_list args;
    va_start(args, format);
    vsnprintf(line + prefix, sizeof(line) - prefix - 2, format, args);
    va_end(args);
    for (char *p = line; *p; ++p)
        if (*p == '\r' || *p == '\n')
            *p = ' ';
    strcat(line, "\r\n");
    DWORD written;
    WriteFile(file, line, (DWORD)strlen(line), &written, NULL);
    CloseHandle(file);
}

static void bootstrap(HMODULE sdl, void *table) {
    wchar_t exe[32768];
    DWORD n = GetModuleFileNameW(NULL, exe, 32768);
    if (!n || n >= 32768 || !env_is(WR_ENV_VERSION, WR_VERSION))
        return;
    const wchar_t *name = wcsrchr(exe, L'\\');
    if (!name)
        return;
    ++name;
    if (!_wcsicmp(name, L"TestGame.exe") && env_is(WR_ENV_INTENT, WR_TEST)) {
        /* Check the actual table that SDL supplied, before the host can fall back. */
        for (size_t i = 0; i < WR_SDL_TABLE_SIZE / sizeof(void *); ++i) {
            MEMORY_BASIC_INFORMATION page;
            void *fn = ((void **)table)[i];
            if (!VirtualQuery(fn, &page, sizeof(page)) || page.AllocationBase != sdl ||
                !(page.Protect & (PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE |
                                  PAGE_EXECUTE_WRITECOPY))) {
                wr_log("TestGame invalid SDL table entry %zu", i);
                return;
            }
        }
        SetEnvironmentVariableW(WR_ENV_INTENT, WR_TEST_OK);
        wr_log("TestGame SDL_DYNAPI_entry v1 0x1a60 OK");
    } else if (!_wcsicmp(name, L"Darkest.exe") && env_is(WR_ENV_INTENT, WR_AUTOLOAD)) {
        if (env_is(WR_ENV_TRACE, L"1"))
            wr_log("BOOTSTRAP SDL_DYNAPI_entry");
        game_bootstrap(sdl, exe);
    }
}

typedef int32_t(__cdecl *Entry)(uint32_t, void *, uint32_t);

__declspec(dllexport) int32_t __cdecl SDL_DYNAPI_entry(uint32_t version, void *table,
                                                       uint32_t size) {
    static LONG started;
    if (version != WR_SDL_VERSION || !table || size != WR_SDL_TABLE_SIZE)
        return -1;
    /* The original entry populates its table directly. Never call an SDL
     * dispatch stub during SDL's lazy initialization, or reload SDL2.dll. */
    HMODULE sdl = GetModuleHandleW(L"SDL2.dll");
    Entry original = sdl ? (Entry)(void *)GetProcAddress(sdl, "SDL_DYNAPI_entry") : NULL;
    if (!original || original == SDL_DYNAPI_entry)
        return -1;
    int32_t result = original(version, table, size);
    if (result == 0 && !InterlockedCompareExchange(&started, 1, 0))
        bootstrap(sdl, table);
    return result;
}
