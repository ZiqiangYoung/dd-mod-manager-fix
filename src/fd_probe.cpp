// In-process status reader for the Windows build of DD1 Mod Manager.
// Uses Godot's C GDExtension ABI. No SteamAPI_Init, IPC session or worker process.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <stdint.h>
#include <wchar.h>
#include "gdextension_interface.h"

namespace {
struct Handle {
    HANDLE h;
    explicit Handle(HANDLE value) : h(value) {}
    ~Handle() {
        if (h && h != INVALID_HANDLE_VALUE)
            CloseHandle(h);
    }
    Handle(const Handle &) = delete;
    Handle &operator=(const Handle &) = delete;
};

enum Flags : int64_t {
    ScanOK = 1,
    Running = 2,
    Busy = 4,
    Associated = 8,
    AppRunning = 16,
    ClientKnown = 32,
    ClientRunning = 64,
    LockKnown = 128
};

int64_t processes() {
    Handle snap(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0));
    if (snap.h == INVALID_HANDLE_VALUE)
        return 0;
    PROCESSENTRY32W item{};
    item.dwSize = sizeof(item);
    if (!Process32FirstW(snap.h, &item))
        return 0;
    do {
        if (!_wcsicmp(item.szExeFile, L"Darkest.exe"))
            return ScanOK | Running;
    } while (Process32NextW(snap.h, &item));
    return GetLastError() == ERROR_NO_MORE_FILES ? ScanOK : 0;
}

int64_t lease() {
    Handle m(OpenMutexW(SYNCHRONIZE | MUTEX_MODIFY_STATE, FALSE,
                        L"Local\\DD1ModManagerSteamSession262060"));
    if (!m.h)
        return GetLastError() == ERROR_FILE_NOT_FOUND ? LockKnown : Busy;
    switch (WaitForSingleObject(m.h, 0)) {
    case WAIT_TIMEOUT:
        return LockKnown | Busy;
    case WAIT_ABANDONED:
    case WAIT_OBJECT_0:
        return ReleaseMutex(m.h) ? LockKnown : Busy;
    default:
        return Busy;
    }
}

bool associated(const wchar_t *key) {
    wchar_t value[16]{};
    return GetEnvironmentVariableW(key, value, 16) == 6 && wcscmp(value, L"262060") == 0;
}

// Resolve once from the manager's own SDK folder. Keep one reference while
// loaded. The official --status helper also uses SteamAPI_IsSteamRunning.
using IsRunning = bool(__cdecl *)();
HMODULE api = nullptr;
IsRunning isRunning = nullptr;

void resolveAPI() {
    wchar_t path[32768];
    constexpr wchar_t suffix[] =
        L"tools\\mod_manager\\addons\\steam_workshop\\bin\\steam_api64.dll";
    DWORD n = GetModuleFileNameW(nullptr, path, 32768);
    if (!n || n >= 32768)
        return;
    wchar_t *file = wcsrchr(path, L'\\');
    if (!file || (file - path) + 1 + sizeof(suffix) / sizeof(wchar_t) > 32768)
        return;
    wcscpy(file + 1, suffix);
    api = LoadLibraryExW(path, nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (api) {
        auto symbol = GetProcAddress(api, "SteamAPI_IsSteamRunning");
        static_assert(sizeof(symbol) == sizeof(isRunning));
        memcpy(&isRunning, &symbol, sizeof(symbol));
    }
}

int64_t status() {
    int64_t flags = processes() | lease();
    if (associated(L"SteamAppId") || associated(L"SteamGameId"))
        flags |= Associated;
    DWORD value = 0, size = sizeof(value);
    if (RegGetValueW(HKEY_CURRENT_USER, L"Software\\Valve\\Steam\\Apps\\262060", L"Running",
                     RRF_RT_REG_DWORD, nullptr, &value, &size) == ERROR_SUCCESS &&
        value)
        flags |= AppRunning;
    if (isRunning) {
        flags |= ClientKnown;
        if (isRunning())
            flags |= ClientRunning;
    }
    return flags;
}

GDExtensionInterfaceGetProcAddress resolve;
GDExtensionClassLibraryPtr lib;
GDExtensionVariantFromTypeConstructorFunc makeInt;
GDExtensionInterfaceVariantDestroy destroyVariant;
void *klass{}, *parent{}, *method{}, *emptyName{}, *emptyString{};

template <class F> F lookup(const char *key) {
    return reinterpret_cast<F>(resolve(key));
}

void call(void *, GDExtensionClassInstancePtr, const GDExtensionConstVariantPtr *,
          GDExtensionInt argc, GDExtensionVariantPtr ret, GDExtensionCallError *err) {
    if (argc) {
        err->error = GDEXTENSION_CALL_ERROR_TOO_MANY_ARGUMENTS;
        err->expected = 0;
        return;
    }
    int64_t result = status();
    destroyVariant(ret);
    makeInt(ret, &result);
    err->error = GDEXTENSION_CALL_OK;
}

void ptrcall(void *, GDExtensionClassInstancePtr, const GDExtensionConstTypePtr *,
             GDExtensionTypePtr ret) {
    if (ret)
        *static_cast<int64_t *>(ret) = status();
}

void initialize(void *, GDExtensionInitializationLevel level) {
    if (level != GDEXTENSION_INITIALIZATION_SCENE)
        return;
    auto name =
        lookup<GDExtensionInterfaceStringNameNewWithUtf8Chars>("string_name_new_with_utf8_chars");
    name(&klass, "ProtonFDProbe");
    name(&parent, "Object");
    name(&method, "read_flags");
    name(&emptyName, "");
    lookup<GDExtensionInterfaceStringNewWithUtf8Chars>("string_new_with_utf8_chars")(&emptyString,
                                                                                     "");
    makeInt = lookup<GDExtensionInterfaceGetVariantFromTypeConstructor>(
        "get_variant_from_type_constructor")(GDEXTENSION_VARIANT_TYPE_INT);
    destroyVariant = lookup<GDExtensionInterfaceVariantDestroy>("variant_destroy");
    GDExtensionClassCreationInfo4 c{};
    c.is_exposed = true;
    c.is_abstract = true;
    lookup<GDExtensionInterfaceClassdbRegisterExtensionClass4>("classdb_register_extension_class4")(
        lib, &klass, &parent, &c);
    GDExtensionPropertyInfo result{
        GDEXTENSION_VARIANT_TYPE_INT, &emptyName, &emptyName, 0, &emptyString, 6};
    GDExtensionClassMethodInfo m{};
    m.name = &method;
    m.call_func = call;
    m.ptrcall_func = ptrcall;
    m.method_flags = GDEXTENSION_METHOD_FLAG_NORMAL | GDEXTENSION_METHOD_FLAG_STATIC;
    m.has_return_value = true;
    m.return_value_info = &result;
    m.return_value_metadata = GDEXTENSION_METHOD_ARGUMENT_METADATA_INT_IS_INT64;
    lookup<GDExtensionInterfaceClassdbRegisterExtensionClassMethod>(
        "classdb_register_extension_class_method")(lib, &klass, &m);
    resolveAPI();
}

void deinitialize(void *, GDExtensionInitializationLevel level) {
    if (level != GDEXTENSION_INITIALIZATION_SCENE)
        return;
    lookup<GDExtensionInterfaceClassdbUnregisterExtensionClass>(
        "classdb_unregister_extension_class")(lib, &klass);
    auto drop = lookup<GDExtensionInterfaceVariantGetPtrDestructor>("variant_get_ptr_destructor");
    auto destroy = drop(GDEXTENSION_VARIANT_TYPE_STRING_NAME);
    destroy(&klass);
    destroy(&parent);
    destroy(&method);
    destroy(&emptyName);
    drop(GDEXTENSION_VARIANT_TYPE_STRING)(&emptyString);
    if (api)
        FreeLibrary(api);
    isRunning = nullptr;
    api = nullptr;
}
} // namespace

extern "C" __declspec(dllexport) GDExtensionBool fix_proton_fd_range_overflow_init(
    GDExtensionInterfaceGetProcAddress proc, GDExtensionClassLibraryPtr library,
    GDExtensionInitialization *init) {
    resolve = proc;
    lib = library;
    init->minimum_initialization_level = GDEXTENSION_INITIALIZATION_SCENE;
    init->userdata = nullptr;
    init->initialize = initialize;
    init->deinitialize = deinitialize;
    return true;
}
