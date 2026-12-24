/* Steam Win64 build 27064903. All image offsets are RVAs, never file offsets. */
#include "game.h"
#include "protocol.h"
#include "runtime.h"
#include <bcrypt.h>
#include <shellapi.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

enum {
    CALL_SITE = 0x3d2c85,
    TRANSITION = 0x3dce10,
    NEXT = 0x2a6e664,
    CURRENT = 0x2a6e668,
    SKIP_FE_FLOW = 0x2a6e6fa,
    PROFILE_PATH = 0x81,
    PROFILE_PENDING = 0x281,
    PACKAGE_MANAGER = 0x118dfe8,
    STEAM_READY = 0x39,
    PACKAGES_BEGIN = 0x20,
    PACKAGES_END = 0x28,
    PACKAGE_NAME = 0x620,
    PACKAGE_SOURCE = 0x6a0
};
static const BYTE original_call[] = {0xe8, 0x86, 0xa1, 0, 0};
_Static_assert(CALL_SITE + 5 + 0xa186 == TRANSITION, "call rel32");
typedef int(__cdecl *PushEvent)(void *);
static PushEvent push_event;
static BYTE *image;
static Runtime runtime;
static SteamMods required, available;
static char expected[PROFILE_PENDING - PROFILE_PATH];
static BYTE *armed_app;

static bool read_memory(const void *p, void *dst, size_t size) {
    SIZE_T got;
    return ReadProcessMemory(GetCurrentProcess(), p, dst, size, &got) && got == size;
}

static bool region(const BYTE *p, size_t size, DWORD protection, const void *base) {
    MEMORY_BASIC_INFORMATION m;
    return VirtualQuery(p, &m, sizeof(m)) && m.State == MEM_COMMIT && !(m.Protect & PAGE_GUARD) &&
           (m.Protect & protection) && (!base || m.AllocationBase == base) &&
           (uintptr_t)p - (uintptr_t)m.BaseAddress <= m.RegionSize &&
           size <= m.RegionSize - ((uintptr_t)p - (uintptr_t)m.BaseAddress);
}

/* Hash the read-only file, not relocated or already instrumented code pages. */
static bool supported_file(const wchar_t *path) {
    static const BYTE sha256[] = {0xf9, 0xd9, 0x14, 0xca, 0x1d, 0x7d, 0x9a, 0xd3, 0xff, 0x4f, 0x15,
                                  0x1a, 0x46, 0xe4, 0x85, 0x3e, 0x53, 0x2c, 0xe1, 0xf5, 0xf1, 0x09,
                                  0xf7, 0x00, 0xb0, 0xc1, 0x38, 0x1a, 0x3f, 0x7e, 0x0d, 0x12};
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL,
                              OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return false;
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    LARGE_INTEGER size;
    BYTE buffer[65536], digest[32];
    bool ok = GetFileSizeEx(file, &size) && size.QuadPart > TRANSITION &&
              size.QuadPart <= 128 * 1024 * 1024 &&
              BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0) == 0 &&
              BCryptCreateHash(alg, &hash, NULL, 0, NULL, 0, 0) == 0;
    while (ok && size.QuadPart) {
        DWORD n,
            want = size.QuadPart < (LONGLONG)sizeof(buffer) ? (DWORD)size.QuadPart : sizeof(buffer);
        ok = ReadFile(file, buffer, want, &n, NULL) && n == want &&
             BCryptHashData(hash, buffer, n, 0) == 0;
        size.QuadPart -= want;
    }
    ok =
        ok && BCryptFinishHash(hash, digest, sizeof(digest), 0) == 0 && !memcmp(digest, sha256, 32);
    if (hash)
        BCryptDestroyHash(hash);
    if (alg)
        BCryptCloseAlgorithmProvider(alg, 0);
    CloseHandle(file);
    return ok;
}

static bool supported_image(void) {
    IMAGE_DOS_HEADER *dos = (void *)image;
    if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew < 0 || dos->e_lfanew > 0x1000)
        return false;
    IMAGE_NT_HEADERS64 nt;
    DWORD data = PAGE_READWRITE | PAGE_WRITECOPY;
    return read_memory(image + dos->e_lfanew, &nt, sizeof(nt)) &&
           nt.Signature == IMAGE_NT_SIGNATURE &&
           nt.FileHeader.Machine == IMAGE_FILE_MACHINE_AMD64 &&
           nt.OptionalHeader.Magic == IMAGE_NT_OPTIONAL_HDR64_MAGIC &&
           nt.OptionalHeader.SizeOfImage > SKIP_FE_FLOW &&
           region(image + NEXT, SKIP_FE_FLOW - NEXT + 1, data, image) &&
           region(image + PACKAGE_MANAGER, sizeof(void *), data, image) &&
           region(image + TRANSITION, 1, PAGE_EXECUTE_READ, image) &&
           region(image + CALL_SITE, 5, PAGE_EXECUTE_READ, image) &&
           !memcmp(image + CALL_SITE, original_call, 5) && !*(int *)(image + CURRENT) &&
           !image[SKIP_FE_FLOW];
}

static bool launch_matches(const wchar_t *path) {
    int argc;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv)
        return false;
    bool slot = false, profile = false, ok = true;
    for (int i = 1; ok && i < argc; ++i) {
        if (!_wcsicmp(argv[i], L"-skipfeflow"))
            ok = false;
        else if (!_wcsicmp(argv[i], L"-profile")) {
            ok = !slot && ++i < argc && *argv[i] && *argv[i] != '-';
            slot = true;
        } else if (!_wcsicmp(argv[i], L"-mod_profile")) {
            ok = !profile && ++i < argc && !wcscmp(argv[i], path);
            profile = true;
        }
    }
    LocalFree(argv);
    return ok && slot && profile;
}

static bool load_profile(void) {
    wchar_t path[512];
    DWORD len = GetEnvironmentVariableW(WR_ENV_PROFILE, path, 512);
    if (len < 4 || len >= 512 || path[1] != ':' || (path[2] != '\\' && path[2] != '/') ||
        !launch_matches(path) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path, -1, expected, sizeof(expected),
                             NULL, NULL))
        return false;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                              FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return false;
    LARGE_INTEGER size;
    DWORD got;
    bool ok = GetFileType(file) == FILE_TYPE_DISK && GetFileSizeEx(file, &size) &&
              size.QuadPart > 0 && size.QuadPart <= WR_MAX_FILE;
    char *buf = ok ? malloc(size.LowPart) : NULL;
    ok = buf && ReadFile(file, buf, size.LowPart, &got, NULL) && got == size.LowPart &&
         profile_parse(buf, got, &required);
    free(buf);
    CloseHandle(file);
    return ok;
}

static bool profile_matches(BYTE *app) {
    char path[sizeof(expected) + 1];
    return app && region(app, PROFILE_PENDING + 1, PAGE_READWRITE | PAGE_WRITECOPY, NULL) &&
           read_memory(app + PROFILE_PATH, path, sizeof(path)) && path[sizeof(expected)] == 1 &&
           !memcmp(path, expected, strlen(expected) + 1);
}

static bool ready(BYTE *manager) {
    return manager &&
           region(manager, STEAM_READY + 1, PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY,
                  NULL) &&
           __atomic_load_n(manager + STEAM_READY, __ATOMIC_ACQUIRE) == 1;
}

/* Only reached after the acquire. Snapshot the vector of package pointers and
 * copy bounded inline strings. An unreadable entry invalidates the snapshot. */
static const SteamMods *snapshot(BYTE *manager) {
    uintptr_t bounds[2];
    _Static_assert(PACKAGES_END == PACKAGES_BEGIN + sizeof(void *), "vector layout");
    if (!read_memory(manager + PACKAGES_BEGIN, bounds, sizeof(bounds)) || bounds[1] < bounds[0] ||
        (bounds[0] | bounds[1]) % sizeof(void *) ||
        bounds[1] - bounds[0] > WR_MAX_MODS * sizeof(void *))
        return NULL;
    BYTE *packages[WR_MAX_MODS];
    size_t bytes = bounds[1] - bounds[0];
    if (bytes && !read_memory((void *)bounds[0], packages, bytes))
        return NULL;
    available.count = 0;
    for (size_t i = 0; i < bytes / sizeof(void *); ++i) {
        BYTE *pkg = packages[i];
        char source[sizeof("Steam")];
        if (!pkg || (uintptr_t)pkg > UINTPTR_MAX - PACKAGE_SOURCE - sizeof(source) ||
            !read_memory(pkg + PACKAGE_SOURCE, source, sizeof(source)))
            return NULL;
        if (memcmp(source, "Steam", sizeof(source)))
            continue;
        char *name = available.names[available.count++];
        if (!read_memory(pkg + PACKAGE_NAME, name, WR_NAME_CAP) || !*name ||
            !memchr(name, 0, WR_NAME_CAP))
            return NULL;
    }
    return &available;
}

static void cancel(void) {
    image[SKIP_FE_FLOW] = 0;
    if (profile_matches(armed_app))
        armed_app[PROFILE_PENDING] = 0;
    if (runtime.reason == MISSING_MOD)
        wr_log("ABORTING missing Steam ID: %s", runtime.missing);
    else if (runtime.reason == TIMEOUT)
        wr_log("ABORTING Workshop timeout after %d ms", WR_TIMEOUT_MS);
    else
        wr_log("ABORTING invalid %s", runtime.reason == BAD_LIST ? "package list" : "game state");
    union {
        uint64_t alignment;
        uint32_t type;
        BYTE bytes[56];
    } event = {.type = 0x100};
    if (push_event(&event) != 1)
        wr_log("SDL_PushEvent(SDL_QUIT) failed or filtered");
}

/* Run on the game's transition thread. Suppress just this frame's transition
 * while waiting, leaving the event loop and Workshop callbacks running. */
__attribute__((used)) static void *transition_gate(BYTE *app) {
    void *original = image + TRANSITION;
    if (runtime.phase == ABORTING)
        return NULL;
    if (runtime.phase == RELEASED || runtime.phase == BOOTSTRAP || runtime.phase == DISABLED)
        return original;
    int current = *(int *)(image + CURRENT), next = *(int *)(image + NEXT);
    if (!armed_app) {
        if (current != 0 || next != 21 || image[SKIP_FE_FLOW] || !profile_matches(app)) {
            wr_log("DISABLED first transition or mod_profile mismatch");
            runtime.phase = DISABLED;
            return original;
        }
        armed_app = app;
        image[SKIP_FE_FLOW] = 1;
        wr_log("ARMED %zu Steam mods", required.count);
    }
    BYTE *manager = NULL;
    if (current == 21 && next == 1)
        memcpy(&manager, image + PACKAGE_MANAGER, sizeof(manager));
    Action action = runtime_step(&runtime, current, next, GetTickCount64(), ready(manager));
    if (action == READ_LIST) {
        if (app != armed_app || !profile_matches(app))
            action = runtime_abort(&runtime, BAD_STATE);
        else
            action = runtime_validate(&runtime, snapshot(manager));
        if (action == PASS)
            wr_log("RELEASED %zu Steam mods", required.count);
    }
    if (action == LOG_WAIT)
        wr_log("WAITING_WORKSHOP %llu ms", (unsigned long long)(runtime.last_log - runtime.start));
    if (action == CANCEL)
        cancel();
    return action == PASS ? original : NULL;
}

/* Preserve Win64 register and stack arguments, including XMM arguments.
 * Tail-dispatch with the game's original return address and shadow space. */
__attribute__((naked)) static void dispatch(void) {
    __asm__ volatile(
        "sub $136, %rsp\n"
        "mov %rcx, 32(%rsp)\nmov %rdx, 40(%rsp)\nmov %r8, 48(%rsp)\nmov %r9, 56(%rsp)\n"
        "movaps %xmm0, 64(%rsp)\nmovaps %xmm1, 80(%rsp)\n"
        "movaps %xmm2, 96(%rsp)\nmovaps %xmm3, 112(%rsp)\n"
        "call transition_gate\n"
        "movaps 64(%rsp), %xmm0\nmovaps 80(%rsp), %xmm1\n"
        "movaps 96(%rsp), %xmm2\nmovaps 112(%rsp), %xmm3\n"
        "mov 32(%rsp), %rcx\nmov 40(%rsp), %rdx\nmov 48(%rsp), %r8\nmov 56(%rsp), %r9\n"
        "add $136, %rsp\ntest %rax,%rax\njz 1f\njmp *%rax\n1: ret\n");
}

static BYTE *near_page(uintptr_t origin) {
    SYSTEM_INFO info;
    GetSystemInfo(&info);
    uintptr_t step = info.dwAllocationGranularity;
    uintptr_t base = origin - origin % step;
    for (uintptr_t d = step; d <= INT32_MAX; d += step) {
        uintptr_t candidates[] = {base + d, base - d};
        for (unsigned i = 0; i < 2; ++i) {
            uintptr_t addr = candidates[i];
            if (addr < (uintptr_t)info.lpMinimumApplicationAddress ||
                addr > (uintptr_t)info.lpMaximumApplicationAddress ||
                (intptr_t)addr - (intptr_t)origin < INT32_MIN)
                continue;
            MEMORY_BASIC_INFORMATION m;
            if (VirtualQuery((void *)addr, &m, sizeof(m)) && m.State == MEM_FREE) {
                BYTE *page =
                    VirtualAlloc((void *)addr, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
                if (page)
                    return page;
            }
        }
    }
    return NULL;
}

static bool install(void) {
    BYTE *site = image + CALL_SITE;
    if (memcmp(site, original_call, 5))
        return false;
    BYTE *page = near_page((uintptr_t)(site + 5));
    if (!page)
        return false;
    /* jmp qword ptr [rip+0], followed by its destination. */
    void (*dest)(void) = dispatch;
    memcpy(page, "\xff\x25\0\0\0\0", 6);
    memcpy(page + 6, &dest, sizeof(dest));
    DWORD old, ignored;
    if (!VirtualProtect(page, 4096, PAGE_EXECUTE_READ, &ignored) ||
        !FlushInstructionCache(GetCurrentProcess(), page, 14) ||
        !VirtualProtect(site, 5, PAGE_EXECUTE_READWRITE, &old)) {
        VirtualFree(page, 0, MEM_RELEASE);
        return false;
    }
    if (!memcmp(site, original_call, 5)) {
        BYTE patch[5] = {0xe8};
        int32_t rel = (int32_t)((intptr_t)page - (intptr_t)(site + 5));
        memcpy(patch + 1, &rel, 4);
        memcpy(site, patch, 5);
        bool ok = FlushInstructionCache(GetCurrentProcess(), site, 5) && !memcmp(site, patch, 5);
        if (ok && VirtualProtect(site, 5, old, &ignored))
            return true;
        if (!memcmp(site, patch, 5)) {
            memcpy(site, original_call, 5);
            FlushInstructionCache(GetCurrentProcess(), site, 5);
        }
    }
    VirtualProtect(site, 5, old, &ignored);
    VirtualFree(page, 0, MEM_RELEASE);
    return false;
}

void game_bootstrap(HMODULE sdl, const wchar_t *exe) {
    image = (BYTE *)GetModuleHandleW(NULL);
    push_event = (PushEvent)(void *)GetProcAddress(sdl, "SDL_PushEvent");
    if (!runtime_begin(&runtime))
        return;
    if (!image || !push_event || !supported_image() || !supported_file(exe))
        wr_log("DISABLED unsupported build, occupied call site or late bootstrap");
    else if (!load_profile() || !required.count)
        wr_log("DISABLED invalid launch/profile or no Steam mods");
    else if (!install() || !runtime_arm(&runtime, &required))
        wr_log("DISABLED transition hook unavailable");
    else
        return;
    runtime.phase = DISABLED;
}
