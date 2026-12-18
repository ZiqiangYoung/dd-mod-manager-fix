#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
int main(int argc, char **argv) {
    HANDLE mutex = NULL;
    if (argc > 1 && *argv[1] == 'm')
        mutex = CreateMutexW(NULL, TRUE, L"Local\\DD1ModManagerSteamSession262060");
    printf("ready %lu\n", GetCurrentProcessId());
    fflush(stdout);
    Sleep(argc > 2 ? (DWORD)atoi(argv[2]) : 5000);
    if (mutex) {
        ReleaseMutex(mutex);
        CloseHandle(mutex);
    }
    return 0;
}
