#pragma once

/* Prefix-local v1. active.json is the shim's selector, never read by the DLL.
 * {"version":1,"dll":"v1\\ddfix_workshop_ready.dll"} (relative to WR_ROOT).
 * Only accept this exact relative path. SDL loads the absolute path as ANSI. */
#define WR_ROOT L"C:\\DDModManagerFix\\workshop-ready\\"
#define WR_ACTIVE WR_ROOT L"active.json"
#define WR_DLL_RELATIVE_ASCII "v1\\ddfix_workshop_ready.dll"
#define WR_DLL_RELATIVE L"" WR_DLL_RELATIVE_ASCII
#define WR_DLL WR_ROOT WR_DLL_RELATIVE

/* Private child environment. Remove -skipfeflow before CreateProcessW. Keep
 * -profile and -mod_profile, passing the latter's exact absolute argv value. */
#define WR_ENV_API L"SDL_DYNAMIC_API"
#define WR_ENV_VERSION L"DDFIX_WORKSHOP_READY_VERSION"
#define WR_VERSION L"1"
#define WR_ENV_INTENT L"DDFIX_WORKSHOP_READY_INTENT"
#define WR_AUTOLOAD L"autoload"
#define WR_TEST L"test-sdl"       /* TestGame.exe only, never installs hooks */
#define WR_TEST_OK L"test-sdl-ok" /* acknowledgement in the child only */
#define WR_ENV_PROFILE L"DDFIX_WORKSHOP_READY_MOD_PROFILE"

#define WR_LOG_DIR L"\\dd-mod-manager-fix" /* relative to LOCALAPPDATA */
#define WR_LOG_FILE L"\\workshop-ready.log"
#define WR_ENV_TRACE L"DDFIX_TRACE" /* 1 enables diagnostics */
#define WR_SDL_VERSION 1
#define WR_SDL_TABLE_SIZE 0x1a60
