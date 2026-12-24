#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "--status")) {
        puts("{\"v\":2,\"event\":\"status\",\"request_id\":\"status\","
             "\"process_scan_ok\":true,\"game_running\":false,\"lease_busy\":false,"
             "\"manager_steam_associated\":false,\"steam_app_running\":false,"
             "\"steam_client_running\":false,\"launch_ready\":true,\"reason\":\"\"}");
        return 0;
    }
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
