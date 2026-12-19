/* DD1 Mod Manager's Start-Process bridge for Proton. Not a PowerShell interpreter. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>
#include <wctype.h>
#include <stdio.h>
#include <stdlib.h>

#define LIMIT 32767
#define VERSION L"dd-mod-manager-fix powershell-shim 0.2.0"

typedef struct {
    wchar_t *file;
    wchar_t *directory;
    wchar_t *arguments;
} Launch;

static void log_line(const wchar_t *message) {
    wchar_t path[LIMIT], line[LIMIT];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", path, LIMIT);
    if (!n || n > LIMIT - 100)
        return;
    wcscat(path, L"\\dd-mod-manager-fix");
    CreateDirectoryW(path, NULL);
    wcscat(path, L"\\powershell-shim.log");
    SYSTEMTIME now;
    GetLocalTime(&now);
    _snwprintf(line, LIMIT - 1, L"[%04u-%02u-%02u %02u:%02u:%02u] pid=%lu %ls\r\n", now.wYear,
               now.wMonth, now.wDay, now.wHour, now.wMinute, now.wSecond, GetCurrentProcessId(),
               message);
    line[LIMIT - 1] = 0;
    int size = WideCharToMultiByte(CP_UTF8, 0, line, -1, NULL, 0, NULL, NULL);
    if (!size)
        return;
    char *utf8 = malloc(size);
    if (!utf8)
        return;
    WideCharToMultiByte(CP_UTF8, 0, line, -1, utf8, size, NULL, NULL);
    HANDLE output = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                                OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (output != INVALID_HANDLE_VALUE) {
        DWORD written;
        WriteFile(output, utf8, size - 1, &written, NULL);
        CloseHandle(output);
    }
    free(utf8);
}

static int fail(const wchar_t *message, DWORD code) {
    wchar_t text[2048];
    _snwprintf(text, 2047, L"ERROR win32=%lu: %ls", code, message);
    text[2047] = 0;
    log_line(text);
    fwprintf(stderr, L"%ls\n", text);
    return code ? (int)code : ERROR_BAD_ARGUMENTS;
}

static void spaces(const wchar_t **cursor) {
    while (iswspace(**cursor))
        ++*cursor;
}

static int append(wchar_t *output, size_t *used, wchar_t character) {
    if (*used >= LIMIT - 1)
        return 0;
    output[(*used)++] = character;
    output[*used] = 0;
    return 1;
}

/* Single-quoted PowerShell literals escape an apostrophe by doubling it. */
static wchar_t *literal(const wchar_t **cursor) {
    spaces(cursor);
    if (**cursor != L'\'')
        return NULL;
    ++*cursor;
    wchar_t *output = calloc(LIMIT, sizeof(wchar_t));
    size_t used = 0;
    if (!output)
        return NULL;
    while (**cursor) {
        wchar_t character = *(*cursor)++;
        if (character == L'\'') {
            if (**cursor != L'\'')
                return output;
            ++*cursor;
        }
        if (!append(output, &used, character))
            break;
    }
    free(output);
    return NULL;
}

/* Start-Process joins an ArgumentList array with spaces, without re-quoting. */
static wchar_t *argument_list(const wchar_t **cursor) {
    spaces(cursor);
    int array = (*cursor)[0] == L'@' && (*cursor)[1] == L'(';
    if (array)
        *cursor += 2;
    wchar_t *output = calloc(LIMIT, sizeof(wchar_t));
    size_t used = 0;
    int count = 0;
    if (!output)
        return NULL;
    spaces(cursor);
    if (array && **cursor == L')') {
        ++*cursor;
        return output;
    }
    for (;;) {
        wchar_t *part = literal(cursor);
        if (!part)
            break;
        int fits = !count || append(output, &used, L' ');
        for (const wchar_t *p = part; fits && *p; ++p)
            fits = append(output, &used, *p);
        free(part);
        if (!fits)
            break;
        ++count;
        const wchar_t *end = *cursor;
        spaces(cursor);
        if (**cursor == L',') {
            ++*cursor;
            continue;
        }
        if (!array) {
            *cursor = end;
            return output;
        }
        if (**cursor == L')') {
            ++*cursor;
            return output;
        }
        break;
    }
    free(output);
    return NULL;
}

static int parse(const wchar_t *script, Launch *launch) {
    const wchar_t *cursor = script;
    spaces(&cursor);
    const wchar_t *verb = L"Start-Process";
    size_t length = wcslen(verb);
    if (_wcsnicmp(cursor, verb, length) || !iswspace(cursor[length]))
        return 0;
    cursor += length;
    for (;;) {
        spaces(&cursor);
        if (!*cursor)
            return launch->file && launch->directory && launch->arguments;
        const wchar_t *start = cursor;
        while (*cursor && !iswspace(*cursor))
            ++cursor;
        size_t size = (size_t)(cursor - start);
        wchar_t **field = NULL;
        if (size == 9 && !_wcsnicmp(start, L"-FilePath", size))
            field = &launch->file;
        if (size == 17 && !_wcsnicmp(start, L"-WorkingDirectory", size))
            field = &launch->directory;
        if (size == 13 && !_wcsnicmp(start, L"-ArgumentList", size))
            field = &launch->arguments;
        if (!field || *field)
            return 0;
        *field = field == &launch->arguments ? argument_list(&cursor) : literal(&cursor);
        if (!*field)
            return 0;
        if (*cursor && !iswspace(*cursor))
            return 0;
    }
}

static int base64_value(wchar_t value) {
    if (value >= L'A' && value <= L'Z')
        return value - L'A';
    if (value >= L'a' && value <= L'z')
        return value - L'a' + 26;
    if (value >= L'0' && value <= L'9')
        return value - L'0' + 52;
    if (value == L'+')
        return 62;
    if (value == L'/')
        return 63;
    return -1;
}

static wchar_t *decode(const wchar_t *encoded) {
    size_t length = wcslen(encoded), bytes = 0;
    if (!length || length > 90000 || length % 4)
        return NULL;
    wchar_t *script = calloc(length / 4 * 3 + sizeof(wchar_t), 1);
    if (!script)
        return NULL;
    BYTE *output = (BYTE *)script;
    for (size_t i = 0; i < length; i += 4) {
        int a = base64_value(encoded[i]), b = base64_value(encoded[i + 1]);
        int c = base64_value(encoded[i + 2]), d = base64_value(encoded[i + 3]);
        if (a < 0 || b < 0)
            goto invalid;
        output[bytes++] = (BYTE)((a << 2) | (b >> 4));
        if (encoded[i + 2] == L'=') {
            if (i + 4 != length || encoded[i + 3] != L'=' || (b & 15))
                goto invalid;
            break;
        }
        if (c < 0)
            goto invalid;
        output[bytes++] = (BYTE)((b << 4) | (c >> 2));
        if (encoded[i + 3] == L'=') {
            if (i + 4 != length || (c & 3))
                goto invalid;
            break;
        }
        if (d < 0)
            goto invalid;
        output[bytes++] = (BYTE)((c << 6) | d);
    }
    if (!bytes || (bytes & 1) || bytes > (LIMIT - 1) * sizeof(wchar_t))
        goto invalid;
    size_t units = bytes / sizeof(wchar_t);
    if (units && script[units - 1] == 0)
        --units;
    if (wmemchr(script, 0, units))
        goto invalid;
    return script;
invalid:
    free(script);
    return NULL;
}

static int absolute(const wchar_t *path) {
    return (wcslen(path) > 2 && iswalpha(path[0]) && path[1] == L':' &&
            (path[2] == L'\\' || path[2] == L'/')) ||
           (path[0] == L'\\' && path[1] == L'\\');
}

/* Installer controls only this prefix's powershell.exe load order. */
static int registry(int argc, wchar_t **argv) {
    HKEY key;
    const wchar_t *path = L"Software\\Wine\\DllOverrides";
    const wchar_t *name = L"powershell.exe";
    LONG error;
    if (!wcscmp(argv[1], L"--get-override") && argc == 2) {
        error = RegOpenKeyExW(HKEY_CURRENT_USER, path, 0, KEY_QUERY_VALUE, &key);
        if (error == ERROR_FILE_NOT_FOUND) {
            wprintf(L"MISSING\n");
            return 0;
        }
        if (error)
            return fail(L"Cannot open Wine load order", error);
        wchar_t value[512] = {0};
        DWORD type = 0, bytes = sizeof(value) - sizeof(wchar_t);
        error = RegQueryValueExW(key, name, NULL, &type, (BYTE *)value, &bytes);
        RegCloseKey(key);
        if (error == ERROR_FILE_NOT_FOUND) {
            wprintf(L"MISSING\n");
            return 0;
        }
        if (error || type != REG_SZ)
            return fail(L"Cannot read Wine load order", error ? error : ERROR_INVALID_DATA);
        wprintf(L"VALUE:%ls\n", value);
        return 0;
    }
    int remove = !wcscmp(argv[1], L"--delete-override") && argc == 2;
    int set = !wcscmp(argv[1], L"--set-override") && argc == 3;
    if (!remove && !set)
        return fail(L"Invalid installer operation", ERROR_BAD_ARGUMENTS);
    error = RegCreateKeyExW(HKEY_CURRENT_USER, path, 0, NULL, 0, KEY_SET_VALUE, NULL, &key, NULL);
    if (error)
        return fail(L"Cannot open Wine load order for update", error);
    if (remove)
        error = RegDeleteValueW(key, name);
    else
        error = RegSetValueExW(key, name, 0, REG_SZ, (const BYTE *)argv[2],
                               (DWORD)((wcslen(argv[2]) + 1) * sizeof(wchar_t)));
    RegCloseKey(key);
    if (remove && error == ERROR_FILE_NOT_FOUND)
        error = ERROR_SUCCESS;
    return error ? fail(L"Cannot update Wine load order", error) : 0;
}

/* Quote argv[0] using Windows command-line escaping, including trailing slashes. */
static wchar_t *command_line(const Launch *launch) {
    wchar_t *line = calloc(LIMIT, sizeof(wchar_t));
    size_t used = 0, slashes = 0;
    if (!line || !append(line, &used, L'"')) {
        free(line);
        return NULL;
    }
    for (const wchar_t *p = launch->file;; ++p) {
        if (*p == L'\\') {
            ++slashes;
            continue;
        }
        size_t needed = (*p == L'"' || !*p) ? 2 * slashes : slashes;
        for (size_t n = 0; n < needed; ++n)
            if (!append(line, &used, L'\\'))
                goto too_long;
        slashes = 0;
        if (*p == L'"' && !append(line, &used, L'\\'))
            goto too_long;
        if (!*p)
            break;
        if (!append(line, &used, *p))
            goto too_long;
    }
    if (!append(line, &used, L'"'))
        goto too_long;
    if (launch->arguments[0]) {
        if (!append(line, &used, L' '))
            goto too_long;
        for (const wchar_t *p = launch->arguments; *p; ++p)
            if (!append(line, &used, *p))
                goto too_long;
    }
    return line;
too_long:
    free(line);
    return NULL;
}

int wmain(int argc, wchar_t **argv) {
    const wchar_t *encoded = NULL, *plain = NULL;
    if (argc >= 2 && (!wcscmp(argv[1], L"--get-override") || !wcscmp(argv[1], L"--set-override") ||
                      !wcscmp(argv[1], L"--delete-override")))
        return registry(argc, argv);
    if (argc == 2 && !wcscmp(argv[1], L"--version")) {
        wprintf(L"%ls\n", VERSION);
        log_line(VERSION);
        return 0;
    }
    for (int i = 1; i < argc; ++i) {
        if (!_wcsicmp(argv[i], L"-NoProfile") || !_wcsicmp(argv[i], L"-NonInteractive"))
            continue;
        if (!_wcsicmp(argv[i], L"-WindowStyle") && i + 1 < argc) {
            if (_wcsicmp(argv[++i], L"Hidden"))
                return fail(L"Only -WindowStyle Hidden is supported", ERROR_BAD_ARGUMENTS);
            continue;
        }
        if (!_wcsicmp(argv[i], L"-EncodedCommand") && i + 1 < argc && !encoded && !plain) {
            encoded = argv[++i];
            continue;
        }
        if (!_wcsicmp(argv[i], L"-Command") && i + 1 < argc && !encoded && !plain) {
            plain = argv[++i];
            continue;
        }
        return fail(L"Unsupported PowerShell invocation", ERROR_BAD_ARGUMENTS);
    }
    wchar_t *decoded = encoded ? decode(encoded) : NULL;
    const wchar_t *script = plain ? plain : decoded;
    if (!script || wcslen(script) >= LIMIT)
        return fail(L"Invalid or missing UTF-16LE command", ERROR_BAD_ARGUMENTS);
    log_line(L"REQUEST " VERSION);
    log_line(script);
    Launch launch = {0};
    if (!parse(script, &launch))
        return fail(L"Expected Start-Process with single-quoted FilePath, WorkingDirectory and "
                    L"ArgumentList",
                    ERROR_BAD_ARGUMENTS);
    if (!absolute(launch.file) || !absolute(launch.directory))
        return fail(L"FilePath and WorkingDirectory must be absolute", ERROR_BAD_PATHNAME);
    DWORD attributes = GetFileAttributesW(launch.directory);
    if (attributes == INVALID_FILE_ATTRIBUTES || !(attributes & FILE_ATTRIBUTE_DIRECTORY))
        return fail(L"WorkingDirectory does not exist", ERROR_PATH_NOT_FOUND);
    wchar_t *line = command_line(&launch);
    if (!line)
        return fail(L"Windows command line is too long", ERROR_BAD_ARGUMENTS);
    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION process = {0};
    startup.cb = sizeof(startup);
    BOOL created = CreateProcessW(launch.file, line, NULL, NULL, FALSE, 0, NULL, launch.directory,
                                  &startup, &process);
    DWORD error = created ? ERROR_SUCCESS : GetLastError();
    free(line);
    free(decoded);
    free(launch.file);
    free(launch.directory);
    free(launch.arguments);
    if (!created)
        return fail(L"CreateProcessW failed", error);
    wchar_t result[128];
    _snwprintf(result, 128, L"STARTED game_pid=%lu", process.dwProcessId);
    log_line(result);
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return 0;
}
