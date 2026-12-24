/* Write the real child process's working directory, argv and environment as UTF-16LE records. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>

int wmain(int argc, wchar_t **argv) {
    if (argc < 2)
        return 1;
    HANDLE output = CreateFileW(argv[1], GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS,
                                FILE_ATTRIBUTE_NORMAL, NULL);
    if (output == INVALID_HANDLE_VALUE)
        return 2;
    wchar_t directory[32767];
    DWORD written;
    DWORD size = GetCurrentDirectoryW(32767, directory);
    if (!size || size >= 32767)
        return 3;
    WriteFile(output, directory, (size + 1) * sizeof(wchar_t), &written, NULL);
    for (int i = 1; i < argc; ++i)
        WriteFile(output, argv[i], (DWORD)((wcslen(argv[i]) + 1) * sizeof(wchar_t)), &written,
                  NULL);
    const wchar_t *keys[] = {L"SDL_DYNAMIC_API", L"DDFIX_WORKSHOP_READY_VERSION",
                             L"DDFIX_WORKSHOP_READY_INTENT", L"DDFIX_WORKSHOP_READY_MOD_PROFILE",
                             L"DDFIX_PROBE_INHERITED"};
    for (size_t i = 0; i < sizeof(keys) / sizeof(*keys); ++i) {
        SetLastError(ERROR_SUCCESS);
        size = GetEnvironmentVariableW(keys[i], directory, 32767);
        /* The test cases expect an absent variable or a non-empty value. */
        if (!size && GetLastError() != ERROR_ENVVAR_NOT_FOUND)
            return 5;
        if (size >= 32767)
            return 4;
        directory[size] = 0;
        WriteFile(output, directory, (size + 1) * sizeof(wchar_t), &written, NULL);
    }
    CloseHandle(output);
    return 0;
}
