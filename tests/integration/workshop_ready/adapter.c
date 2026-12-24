/* Exercise the private adapter with synthetic memory. No production test
 * override for the executable name, SHA-256 or call-site checks. */
#include "game.c"
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>

static unsigned quits;
static int __cdecl capture(void *event) {
    assert(*(uint32_t *)event == 0x100);
    ++quits;
    return 1;
}

void wr_log(const char *format, ...) {
    va_list args;
    va_start(args, format);
    vprintf(format, args);
    va_end(args);
    puts("");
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
    push_event = capture;
    assert(!launch_matches(L"C:/wrong.json"));
    assert(SetEnvironmentVariableW(WR_ENV_PROFILE, L"C:/test profile.json"));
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

int main(void) {
    Transition call = fixture();
    start(call, false);
    start(call, true);
    BYTE **bounds[] = {entries, entries + 1};
    memcpy(manager + PACKAGES_BEGIN, bounds, sizeof(bounds));
    strcpy((char *)package + PACKAGE_NAME, "123");
    strcpy((char *)package + PACKAGE_SOURCE, "Local");
    __atomic_store_n(manager + STEAM_READY, 1, __ATOMIC_RELEASE);
    assert(!call(app, 9) && quits == 1 && !image[SKIP_FE_FLOW] && !app[PROFILE_PENDING]);
    strcpy((char *)package + PACKAGE_SOURCE, "Steam");
    assert(!call(app, 9) && quits == 1 && runtime.reason == MISSING_MOD);
    start(call, true);
    runtime.start = GetTickCount64() - WR_TIMEOUT_MS;
    assert(!call(app, 9) && quits == 2 && runtime.reason == TIMEOUT);
    start(call, true);
    memcpy(manager + PACKAGES_BEGIN, bounds, sizeof(bounds));
    __atomic_store_n(manager + STEAM_READY, 1, __ATOMIC_RELEASE);
    assert(call(app, 99) == 99 && runtime.phase == RELEASED);
    manager[STEAM_READY] = 0;
    assert(call(app, 100) == 100 && quits == 2);
    puts("synthetic adapter: occupied site, relay, profile mismatch, hold, abort, release OK");
    return 0;
}
