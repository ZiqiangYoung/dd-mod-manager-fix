#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include "protocol.h"

typedef int(__cdecl *Init)(uint32_t);
typedef void(__cdecl *GetVersionSDL)(unsigned char *);
typedef void(__cdecl *Quit)(void);
typedef int(__cdecl *Event)(void *);
typedef int32_t(__cdecl *Entry)(uint32_t, void *, uint32_t);

/* Mirror the shim. In particular, keep the PE path out of Proton's Unix SDL. */
static int launch_child(void) {
    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION child = {0};
    wchar_t cmd[] = L"TestGame.exe --child";
    startup.cb = sizeof(startup);
    if (!SetEnvironmentVariableW(WR_ENV_API, WR_DLL) ||
        !SetEnvironmentVariableW(WR_ENV_INTENT, WR_TEST) ||
        !SetEnvironmentVariableW(WR_ENV_VERSION, WR_VERSION) ||
        !CreateProcessW(NULL, cmd, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &child))
        return 7;
    CloseHandle(child.hThread);
    DWORD code;
    BOOL done = WaitForSingleObject(child.hProcess, 15000) == WAIT_OBJECT_0 &&
                GetExitCodeProcess(child.hProcess, &code);
    CloseHandle(child.hProcess);
    return done ? (int)code : 8;
}

int main(int argc, char **argv) {
    if (argc == 1)
        return launch_child();
    if (argc != 2 || strcmp(argv[1], "--child"))
        return 9;
    HMODULE sdl = LoadLibraryW(L"SDL2.dll");
    if (!sdl || GetModuleHandleW(L"ddfix_workshop_ready.dll"))
        return 1;
    Init init = (Init)(void *)GetProcAddress(sdl, "SDL_Init");
    GetVersionSDL version = (GetVersionSDL)(void *)GetProcAddress(sdl, "SDL_GetVersion");
    Event push = (Event)(void *)GetProcAddress(sdl, "SDL_PushEvent");
    Event poll = (Event)(void *)GetProcAddress(sdl, "SDL_PollEvent");
    Quit quit = (Quit)(void *)GetProcAddress(sdl, "SDL_Quit");
    if (!init || !version || !push || !poll || !quit || init(0x4000)) /* SDL_INIT_EVENTS */
        return 2;
    HMODULE fix = GetModuleHandleW(L"ddfix_workshop_ready.dll");
    wchar_t intent[32];
    if (!fix || GetEnvironmentVariableW(WR_ENV_INTENT, intent, 32) != wcslen(WR_TEST_OK) ||
        wcscmp(intent, WR_TEST_OK) || !SetEnvironmentVariableW(WR_ENV_INTENT, WR_TEST))
        return 3;
    unsigned char v[3];
    version(v);
    union {
        uint64_t alignment;
        uint32_t type;
        unsigned char data[56];
    } event = {.type = 0x100};
    if (push(&event) != 1 || poll(&event) != 1 || event.type != 0x100)
        return 4;
    /* A second entry call must forward, but not rerun bootstrap. */
    Entry entry = (Entry)(void *)GetProcAddress(fix, "SDL_DYNAPI_entry");
    void *table[WR_SDL_TABLE_SIZE / sizeof(void *)] = {0};
    if (!entry || entry(2, table, sizeof(table)) >= 0 || entry(1, table, 8) >= 0 ||
        entry(1, table, sizeof(table)) != 0)
        return 5;
    for (size_t i = 0; i < sizeof(table) / sizeof(*table); ++i)
        if (!table[i])
            return 6;
    if (GetEnvironmentVariableW(WR_ENV_INTENT, intent, 32) != wcslen(WR_TEST) ||
        wcscmp(intent, WR_TEST))
        return 10;
    quit();
    printf("SDL %u.%u.%u: SDL_Init, SDL_QUIT push/poll, SDL_Quit, %zu slots OK\n", v[0], v[1], v[2],
           sizeof(table) / sizeof(*table));
    return 0;
}
