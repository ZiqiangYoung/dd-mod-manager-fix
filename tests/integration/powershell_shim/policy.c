/* Host tests use the same private policy helpers as the PE bridge. */
#include "launch_policy.c"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void arguments(void) {
    assert(game_path(L"Z:/Steam/_Windows\\Win64/DARKEST.exe"));
    assert(!game_path(L"C:\\_windowsnosteam\\win64\\Darkest.exe"));
    assert(!game_path(L"C:\\else_windows\\win64\\Darkest.exe"));
    assert(!game_path(L"C:\\_windows\\win64\\Darkest.exe.bak"));
    assert(!game_path(L"Darkest.exe"));
    wchar_t *args[] = {L"game",         L"-skipfeflow",
                       L"-profile",     L"steam_profile_1",
                       L"-mod_profile", L"C:/中文 有 空格/file.json",
                       L"-PROFILE",     L"2"};
    assert(match_arguments(6, args) == args[5]);
    assert(!match_arguments(8, args));
    args[6] = L"-mod_profile";
    args[7] = args[5];
    assert(!match_arguments(8, args));
    assert(!match_arguments(5, args));
    args[5] = L"C:relative";
    assert(!match_arguments(6, args));
    args[5] = L"Z:\\x.json";
    args[3] = L"-other";
    assert(!match_arguments(6, args));
    args[3] = L"";
    assert(!match_arguments(6, args));
    args[3] = L"1";
    args[1] = L"-skipfeflowExtra";
    assert(!match_arguments(6, args));

    wchar_t *values[] = {L"game path", L"-skipfeflow", L"",    L"x -skipfeflow", L"a\"b",
                         L"path \\",   L"-SKIPFEFLOW", L"keep"};
    wchar_t line[256];
    assert(without_skip(line, 256, 8, values));
    assert(
        !wcscmp(line, L"\"game path\" \"\" \"x -skipfeflow\" \"a\\\"b\" \"path \\\\\" \"keep\""));
    size_t len = wcslen(line);
    assert(without_skip(line, len + 1, 8, values));
    assert(!without_skip(line, len, 8, values));
}

#define DLL_JSON "\"v1\\\\ddfix_workshop_ready.dll\""
static void decisions(void) {
    const char active[] = "{\"version\":1,\"dll\":" DLL_JSON "}";
    const char reordered[] = " { \"dll\" : " DLL_JSON ", \"version\" : 1 }\n";
    assert(selector_parse(reordered, strlen(reordered)));
    const char *bad[] = {"",
                         "{}",
                         "{\"version\":1}",
                         "{\"dll\":" DLL_JSON "}",
                         "{\"version\":2,\"dll\":" DLL_JSON "}",
                         "{\"version\":1.0,\"dll\":" DLL_JSON "}",
                         "{\"version\":1,\"dll\":" DLL_JSON ",\"extra\":1}",
                         "{\"version\":1,\"dll\":" DLL_JSON ",\"dll\":" DLL_JSON "}",
                         "{\"version\":1,\"version\":1,\"dll\":" DLL_JSON "}",
                         "{\"version\":1,\"dll\":" DLL_JSON "}x",
                         "{\"version\":1,\"dll\":\"v1/ddfix_workshop_ready.dll\"}",
                         "{\"version\":1,\"dll\":\"..\\\\ddfix_workshop_ready.dll\"}",
                         "{\"version\":1,\"dll\":\"C:\\\\evil.dll\"}"};
    const char local[] = "{\"mods\":[{\"name\":\"123\",\"source\":\"Local\"}],\"version\":1}";
    const char steam[] = "{\"mods\":[{\"name\":\"123\",\"source\":\"Steam\"}],\"version\":1}";
    for (size_t i = 0; i < sizeof(bad) / sizeof(*bad); ++i) {
        assert(!selector_parse(bad[i], strlen(bad[i])));
        Decision d = decide(steam, strlen(steam), bad[i], strlen(bad[i]), true, false);
        assert(d.reason && !d.steam);
    }
    assert(!selector_parse(active, sizeof(active)));
    assert(!selector_parse(active, WR_MAX_SELECTOR + 1));
    Decision d = decide(local, strlen(local), NULL, 0, false, true);
    assert(!d.reason && !d.steam);
    d = decide(steam, strlen(steam), active, strlen(active), true, false);
    assert(!d.reason && d.steam == 1);
    assert(decide(steam, strlen(steam), active, strlen(active), true, true).reason);
    assert(decide(steam, strlen(steam), active, strlen(active), false, false).reason);
    assert(decide(NULL, 0, active, strlen(active), true, false).reason);
    assert(decide("{}", 2, active, strlen(active), true, false).reason);
}

static void environment(void) {
    const wchar_t parent[] = L"Z=中文\0=C:=C:\\work\0sdl_dynamic_api=\0"
                             L"ddfix_workshop_ready_version=old\0A=a=b\0";
    assert(!api_conflict(parent));
    const wchar_t *expected[] = {
        L"=C:=C:\\work",
        L"A=a=b",
        L"DDFIX_WORKSHOP_READY_INTENT=autoload",
        L"DDFIX_WORKSHOP_READY_MOD_PROFILE=C:/有 空格.json",
        L"DDFIX_WORKSHOP_READY_VERSION=1",
        L"SDL_DYNAMIC_API=C:\\DDModManagerFix\\workshop-ready\\v1\\ddfix_workshop_ready.dll",
        L"Z=中文"};
    wchar_t *child = child_environment(parent, L"C:/有 空格.json");
    assert(child);
    const wchar_t *entry = child;
    for (size_t i = 0; i < sizeof(expected) / sizeof(*expected); ++i) {
        assert(!wcscmp(entry, expected[i]));
        entry += wcslen(entry) + 1;
    }
    assert(!*entry);
    free(child);
    const wchar_t external[] = L"sdl_dynamic_api=other.dll\0" WR_ENV_INTENT L"=autoload\0";
    assert(api_conflict(external));
    child = child_environment(external, NULL);
    assert(child && !wcscmp(child, L"sdl_dynamic_api=other.dll") && !child[wcslen(child) + 1]);
    free(child);
}

int main(void) {
    arguments();
    decisions();
    environment();
    puts("launch policy: scope, quoting, selector, Steam/local, fail-closed, environment OK");
    return 0;
}
