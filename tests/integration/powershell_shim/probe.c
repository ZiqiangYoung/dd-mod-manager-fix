/* Write the real child process's working directory and argv as UTF-16LE records. */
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
    CloseHandle(output);
    return 0;
}
