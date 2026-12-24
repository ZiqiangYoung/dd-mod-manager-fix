/* Exercise the private adapter with synthetic memory. No production test
 * override for the executable name, SHA-256 or call-site checks. */
#include "game.c"
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>

static FILE *report;

void wr_log(const char *format, ...) {
    va_list args;
    va_start(args, format);
    vfprintf(report, format, args);
    va_end(args);
    fputc('\n', report);
    fflush(report);
}

static BYTE app[PROFILE_PENDING + 1], manager[STEAM_READY + 1], package[PACKAGE_SOURCE + 64];
static BYTE *entries[] = {package};
typedef int (*Transition)(BYTE *, int);

/* Build 27064903 reads current at RVA 0x3dce45 and next at 0x3dce4b.
 * Keep the fixture independent of the adapter's address definitions. */
_Static_assert(NEXT == 0x2a6e664, "next_state RVA");
_Static_assert(CURRENT == 0x2a6e668, "current_state RVA");

static void set_states(int current, int next) {
    *(int *)(image + 0x2a6e664) = next;
    *(int *)(image + 0x2a6e668) = current;
}

static Transition fixture(void) {
    image = VirtualAlloc(NULL, SKIP_FE_FLOW + 1, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    assert(image);
    assert(!supported_image());
    IMAGE_DOS_HEADER *dos = (void *)image;
    dos->e_magic = IMAGE_DOS_SIGNATURE;
    dos->e_lfanew = 0x100;
    IMAGE_NT_HEADERS64 *nt = (void *)(image + dos->e_lfanew);
    nt->Signature = IMAGE_NT_SIGNATURE;
    nt->FileHeader.Machine = IMAGE_FILE_MACHINE_AMD64;
    nt->OptionalHeader.Magic = IMAGE_NT_OPTIONAL_HDR64_MAGIC;
    nt->OptionalHeader.SizeOfImage = SKIP_FE_FLOW + 1;
    BYTE *site = image + CALL_SITE;
    site[0] = 0xe9;
    assert(!install() && site[0] == 0xe9 && !image[SKIP_FE_FLOW]);
    /* sub rsp,40 / call transition / add rsp,40 / ret. The original
     * transition returns the second integer argument. */
    memcpy(site - 4, "\x48\x83\xec\x28", 4);
    memcpy(site, original_call, 5);
    memcpy(site + 5, "\x48\x83\xc4\x28\xc3", 5);
    memcpy(image + TRANSITION, "\x89\xd0\xc3", 3);
    DWORD old;
    assert(VirtualProtect(site - 4, 14, PAGE_EXECUTE_READ, &old));
    assert(VirtualProtect(image + TRANSITION, 3, PAGE_EXECUTE_READ, &old));
    assert(FlushInstructionCache(GetCurrentProcess(), NULL, 0));
    Transition call = (Transition)(void *)(site - 4);
    assert(call(app, 7) == 7);
    set_states(21, 0);
    assert(!supported_image());
    set_states(0, 21);
    assert(supported_image());
    image[SKIP_FE_FLOW] = 1;
    assert(!supported_image());
    image[SKIP_FE_FLOW] = 0;
    assert(install() && !install() && !supported_image());
    assert(!memcmp(image + TRANSITION, "\x89\xd0\xc3", 3));
    assert(region(site, 5, PAGE_EXECUTE_READ, image));
    assert(!image[SKIP_FE_FLOW]);
    assert(!launch_matches(L"C:/wrong.json"));
    assert(load_profile() && !strcmp(expected, "C:/test profile.json"));
    assert(required.count == 1 && !strcmp(required.names[0], "123"));
    BYTE *ptr = manager;
    memcpy(image + PACKAGE_MANAGER, &ptr, sizeof(ptr));
    return call;
}

static void start(Transition call, bool valid) {
    runtime = (Runtime){0};
    armed_app = NULL;
    image[SKIP_FE_FLOW] = 0;
    set_states(0, 21);
    assert(runtime_begin(&runtime) && runtime_arm(&runtime, &required));
    strcpy((char *)app + PROFILE_PATH, valid ? expected : "C:/wrong.json");
    app[PROFILE_PENDING] = 1;
    assert(call(app, 42) == 42 && image[SKIP_FE_FLOW] == valid);
    set_states(21, 1);
    memset(manager, 0xff, sizeof(manager)); /* inaccessible list until publication */
    manager[STEAM_READY] = 0;
    assert(call(app, 43) == (valid ? 0 : 43));
    if (valid)
        assert(runtime.phase == WAITING_WORKSHOP);
}

static void publish(const char *source) {
    BYTE **bounds[] = {entries, entries + 1};
    memcpy(manager + PACKAGES_BEGIN, bounds, sizeof(bounds));
    strcpy((char *)package + PACKAGE_NAME, "123");
    strcpy((char *)package + PACKAGE_SOURCE, source);
    __atomic_store_n(manager + STEAM_READY, 1, __ATOMIC_RELEASE);
}

/* A forwarded load always has a visible side effect, including on a late retry. */
static bool frame(Transition call) {
    int result = call(app, 99);
    if (!result)
        return false;
    assert(result == 99);
    FILE *save = fopen("saves/slot.bin", "r+b");
    assert(save && fseek(save, 0, SEEK_END) == 0);
    assert(fputc('!', save) == '!' && fclose(save) == 0);
    return true;
}

static void environment(const wchar_t *name, const wchar_t *value) {
    wchar_t buffer[256];
    DWORD size = GetEnvironmentVariableW(name, buffer, 256);
    if (value)
        assert(size == wcslen(value) && !wcscmp(buffer, value));
    else
        assert(!size && GetLastError() == ERROR_ENVVAR_NOT_FOUND);
}

typedef int(__cdecl *Init)(uint32_t);
typedef void(__cdecl *Quit)(void);

static void exercise(HMODULE sdl, const char *scenario) {
    PushEvent poll = (PushEvent)(void *)GetProcAddress(sdl, "SDL_PollEvent");
    push_event = (PushEvent)(void *)GetProcAddress(sdl, "SDL_PushEvent");
    assert(push_event && poll);
    union {
        uint64_t align;
        uint32_t type;
        BYTE data[56];
    } event;
    Transition call = fixture();
    start(call, false);
    start(call, true);
    for (int i = 0; i < 8; ++i) {
        Sleep(16);
        assert(!frame(call) && runtime.phase == WAITING_WORKSHOP && !poll(&event));
    }
    wr_log("21 -> 1 held for 8 frames");
    if (!strcmp(scenario, "delayed")) {
        publish("Steam");
        assert(frame(call) && runtime.phase == RELEASED);
        manager[STEAM_READY] = 0;
        assert(call(app, 100) == 100 && !poll(&event));
        return;
    }
    if (!strcmp(scenario, "missing")) {
        publish("Local");
        assert(!frame(call) && runtime.reason == MISSING_MOD);
    } else {
        assert(!strcmp(scenario, "timeout"));
        while (runtime.phase == WAITING_WORKSHOP) {
            Sleep(16);
            assert(!frame(call));
        }
        assert(runtime.reason == TIMEOUT && GetTickCount64() - runtime.start >= WR_TIMEOUT_MS);
    }
    assert(runtime.phase == ABORTING && !image[SKIP_FE_FLOW] && !app[PROFILE_PENDING]);
    publish("Steam");
    for (int i = 0; i < 8; ++i)
        assert(!frame(call) && runtime.phase == ABORTING);
    assert(poll(&event) == 1 && event.type == 0x100 && !poll(&event));
    wr_log("permanent ABORTING, SDL_QUIT received");
}

int main(int argc, char **argv) {
    report = fopen("result.log", "w");
    assert(report && argc == 7);
    assert(!strcmp(argv[1], "-profile") && !strcmp(argv[2], "steam_profile_1"));
    assert(!strcmp(argv[3], "-mod_profile") && !strcmp(argv[4], "C:/test profile.json"));
    assert(!strcmp(argv[5], "-case"));
    const char *scenario = argv[6];
    bool conflict = !strcmp(scenario, "conflict");
    bool guarded = !conflict && strcmp(scenario, "missing-dll");
    environment(WR_ENV_API, guarded ? WR_DLL : conflict ? L"C:\\External\\foreign.dll" : NULL);
    environment(WR_ENV_PROFILE, guarded ? L"C:/test profile.json" : NULL);
    environment(WR_ENV_VERSION, guarded ? WR_VERSION : NULL);
    environment(WR_ENV_INTENT, guarded ? WR_AUTOLOAD : NULL);
    assert(!GetModuleHandleW(WR_DLL));
    if (guarded) {
        HMODULE sdl = LoadLibraryW(L"SDL2.dll");
        assert(sdl);
        Init init = (Init)(void *)GetProcAddress(sdl, "SDL_Init");
        Quit quit = (Quit)(void *)GetProcAddress(sdl, "SDL_Quit");
        assert(init && quit && !init(0x4000));
        HMODULE dll = GetModuleHandleW(L"ddfix_workshop_ready.dll");
        wchar_t path[MAX_PATH];
        assert(dll && GetModuleFileNameW(dll, path, MAX_PATH) == wcslen(WR_DLL));
        assert(!_wcsicmp(path, WR_DLL));
        /* The installed DLL rejects this synthetic PE. Exercise the identical
         * adapter on fixture memory with the real SDL queue in this child. */
        exercise(sdl, scenario);
        quit();
    }
    wr_log("PASS %s", scenario);
    return fclose(report);
}
