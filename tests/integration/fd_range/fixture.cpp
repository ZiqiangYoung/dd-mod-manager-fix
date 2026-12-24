/* Offline dependencies for the stock manager's headless session checks.
 * Godot type-checks save and archive scripts during startup. Any attempt
 * to actually use those operations must fail the test. */
#include <stddef.h>
#include "gdextension_interface.h"
#include <stdlib.h>
#include <string.h>
static GDExtensionInterfaceGetProcAddress resolve;
static GDExtensionClassLibraryPtr lib;
static void *klass, *parent, *empty, *str, *methods[5];
static int count;
static const char *class_name;
template <class F> F lookup(const char *key) {
    return reinterpret_cast<F>(resolve(key));
}
static void fail(void *, GDExtensionClassInstancePtr, const GDExtensionConstVariantPtr *,
                 GDExtensionInt, GDExtensionVariantPtr, GDExtensionCallError *) {
    abort();
}
static void ptrfail(void *, GDExtensionClassInstancePtr, const GDExtensionConstTypePtr *,
                    GDExtensionTypePtr) {
    abort();
}
static void initialize(void *, GDExtensionInitializationLevel level) {
    if (!class_name || level != GDEXTENSION_INITIALIZATION_SCENE)
        return;
    auto name =
        lookup<GDExtensionInterfaceStringNameNewWithUtf8Chars>("string_name_new_with_utf8_chars");
    name(&klass, class_name);
    name(&parent, "RefCounted");
    name(&empty, "");
    lookup<GDExtensionInterfaceStringNewWithUtf8Chars>("string_new_with_utf8_chars")(&str, "");
    GDExtensionClassCreationInfo4 c{};
    c.is_exposed = true;
    lookup<GDExtensionInterfaceClassdbRegisterExtensionClass4>("classdb_register_extension_class4")(
        lib, &klass, &parent, &c);
    auto add = [&](const char *key, GDExtensionVariantType t) {
        name(&methods[count], key);
        GDExtensionPropertyInfo result{t, &empty, &empty, 0, &str, 6};
        GDExtensionClassMethodInfo m{};
        m.name = &methods[count++];
        m.call_func = fail;
        m.ptrcall_func = ptrfail;
        m.method_flags = GDEXTENSION_METHOD_FLAG_NORMAL | GDEXTENSION_METHOD_FLAG_VARARG |
                         GDEXTENSION_METHOD_FLAG_STATIC;
        m.has_return_value = true;
        m.return_value_info = &result;
        lookup<GDExtensionInterfaceClassdbRegisterExtensionClassMethod>(
            "classdb_register_extension_class_method")(lib, &klass, &m);
    };
    if (!strcmp(class_name, "DsonConverter")) {
        add("decode_to_dict", GDEXTENSION_VARIANT_TYPE_DICTIONARY);
        add("decode_save_slot", GDEXTENSION_VARIANT_TYPE_DICTIONARY);
        add("encode_from_dict", GDEXTENSION_VARIANT_TYPE_PACKED_BYTE_ARRAY);
        add("encode_from_plain_json", GDEXTENSION_VARIANT_TYPE_PACKED_BYTE_ARRAY);
        add("validate_created_save", GDEXTENSION_VARIANT_TYPE_STRING);
    } else {
        add("open", GDEXTENSION_VARIANT_TYPE_INT);
        add("close", GDEXTENSION_VARIANT_TYPE_INT);
        add("get_files", GDEXTENSION_VARIANT_TYPE_PACKED_STRING_ARRAY);
        add("get_last_error", GDEXTENSION_VARIANT_TYPE_STRING);
        add("read_file", GDEXTENSION_VARIANT_TYPE_PACKED_BYTE_ARRAY);
    }
}
static void deinitialize(void *, GDExtensionInitializationLevel level) {
    if (!class_name || level != GDEXTENSION_INITIALIZATION_SCENE)
        return;
    lookup<GDExtensionInterfaceClassdbUnregisterExtensionClass>(
        "classdb_unregister_extension_class")(lib, &klass);
    auto drop = lookup<GDExtensionInterfaceVariantGetPtrDestructor>("variant_get_ptr_destructor");
    auto destroy = drop(GDEXTENSION_VARIANT_TYPE_STRING_NAME);
    destroy(&klass);
    destroy(&parent);
    destroy(&empty);
    for (int i = 0; i < count; i++)
        destroy(&methods[i]);
    drop(GDEXTENSION_VARIANT_TYPE_STRING)(&str);
}

#define EXTENSION(entry, type)                                                                     \
    extern "C" __declspec(dllexport) GDExtensionBool entry(                                        \
        GDExtensionInterfaceGetProcAddress proc, GDExtensionClassLibraryPtr library,               \
        GDExtensionInitialization *init) {                                                         \
        resolve = proc;                                                                            \
        lib = library;                                                                             \
        class_name = type;                                                                         \
        init->minimum_initialization_level = GDEXTENSION_INITIALIZATION_SCENE;                     \
        init->userdata = nullptr;                                                                  \
        init->initialize = initialize;                                                             \
        init->deinitialize = deinitialize;                                                         \
        return true;                                                                               \
    }

EXTENSION(gdext_rust_init, "DsonConverter")
EXTENSION(archive_extractor_init, "ArchiveReaderExtension")
EXTENSION(dd1_conflict_analyzer_init, nullptr)
EXTENSION(steam_cloud_register_init, nullptr)

extern "C" __declspec(dllexport) bool SteamAPI_IsSteamRunning(void) {
    return false;
}
