#include "profile.h"
#include "protocol.h"
#include <string.h>

enum { MAX_DEPTH = 32, MAX_STRING = 4096 };
typedef struct {
    const unsigned char *p, *end;
    SteamMods *mods;
} Parser;

static bool take(Parser *s, unsigned char c) {
    if (s->p == s->end || *s->p != c)
        return false;
    ++s->p;
    return true;
}

static void space(Parser *s) {
    while (take(s, ' ') || take(s, '\t') || take(s, '\r') || take(s, '\n')) {
    }
}

static bool hex4(Parser *s, unsigned *value) {
    unsigned x = 0;
    for (int i = 0; i < 4; ++i) {
        if (s->p == s->end)
            return false;
        unsigned c = *s->p++;
        if (c >= '0' && c <= '9')
            x = x * 16 + c - '0';
        else if ((c | 32) >= 'a' && (c | 32) <= 'f')
            x = x * 16 + (c | 32) - 'a' + 10;
        else
            return false;
    }
    *value = x;
    return true;
}

static bool escape(Parser *s, unsigned *cp) {
    if (s->p == s->end)
        return false;
    unsigned c = *s->p++;
    if (c != 'u') {
        const char codes[] = "\"\\/bfnrt";
        const char *pos = strchr(codes, c);
        if (!c || !pos)
            return false;
        *cp = "\"\\/\b\f\n\r\t"[pos - codes];
        return true;
    }
    if (!hex4(s, cp))
        return false;
    if (*cp >= 0xd800 && *cp <= 0xdbff) {
        unsigned low;
        if (!take(s, '\\') || !take(s, 'u') || !hex4(s, &low) || low < 0xdc00 || low > 0xdfff)
            return false;
        *cp = 0x10000 + ((*cp - 0xd800) << 10) + low - 0xdc00;
    }
    return true;
}

static bool scalar(Parser *s, unsigned *cp) {
    unsigned c = *s->p++;
    if (c == '\\')
        return escape(s, cp);
    if (c < 0x80) {
        *cp = c;
        return c >= 32;
    }
    if (c < 0xc2 || c > 0xf4)
        return false;
    unsigned n = c < 0xe0 ? 1 : c < 0xf0 ? 2 : 3;
    *cp = c & (0x3f >> n);
    for (unsigned i = 0; i < n; ++i) {
        if (s->p == s->end || (*s->p & 0xc0) != 0x80)
            return false;
        *cp = (*cp << 6) | (*s->p++ & 63);
    }
    return n == 1 || *cp >= (n == 2 ? 0x800u : 0x10000u);
}

/* Validate even ignored strings. Reject embedded NUL to keep exact C comparisons. */
static bool string(Parser *s, char *dst, size_t cap) {
    size_t used = 0;
    if (!take(s, '"'))
        return false;
    while (s->p < s->end) {
        if (take(s, '"')) {
            if (dst)
                dst[used] = 0;
            return true;
        }
        unsigned cp;
        if (!scalar(s, &cp) || !cp || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff))
            return false;
        unsigned n = cp < 0x80 ? 1 : cp < 0x800 ? 2 : cp < 0x10000 ? 3 : 4;
        if (used + n >= cap)
            return false;
        if (dst) {
            for (unsigned i = n - 1; i; --i) {
                dst[used + i] = (char)(0x80 | (cp & 63));
                cp >>= 6;
            }
            dst[used] = (char)(cp | (unsigned[]){0, 0, 0xc0, 0xe0, 0xf0}[n]);
        }
        used += n;
    }
    return false;
}

static bool digits(Parser *s) {
    const unsigned char *start = s->p;
    while (s->p < s->end && *s->p >= '0' && *s->p <= '9')
        ++s->p;
    return s->p > start;
}

static bool primitive(Parser *s) {
    const char *words[] = {"true", "false", "null"};
    for (size_t i = 0; i < 3; ++i) {
        size_t len = strlen(words[i]);
        if ((size_t)(s->end - s->p) >= len && !memcmp(s->p, words[i], len)) {
            s->p += len;
            return true;
        }
    }
    take(s, '-');
    if (!take(s, '0') && !digits(s))
        return false;
    if (take(s, '.') && !digits(s))
        return false;
    if (take(s, 'e') || take(s, 'E')) {
        if (!take(s, '-'))
            take(s, '+');
        return digits(s);
    }
    return true;
}

typedef enum { ROOT, MODS, MOD, OTHER } Schema;

static bool value(Parser *s, Schema schema, unsigned depth) {
    if (depth > MAX_DEPTH || s->p == s->end)
        return false;
    bool object = take(s, '{');
    if (!object && !take(s, '['))
        return schema == OTHER && (*s->p == '"' ? string(s, NULL, MAX_STRING + 1) : primitive(s));
    if (schema != OTHER && object != (schema != MODS))
        return false;

    char key[256], name[WR_NAME_CAP], source[64];
    bool has_version = false, has_mods = false, has_name = false, has_source = false;
    unsigned char close = object ? '}' : ']';
    space(s);
    if (take(s, close))
        return schema == OTHER || schema == MODS;
    size_t count = 0;
    do {
        if (++count > WR_MAX_MODS)
            return false;
        space(s);
        if (object) {
            if (!string(s, key, sizeof(key)))
                return false;
            space(s);
            if (!take(s, ':'))
                return false;
            space(s);
        }
        if (schema == ROOT && !strcmp(key, "version")) {
            if (has_version || !take(s, '1'))
                return false;
            has_version = true;
        } else if (schema == ROOT && !strcmp(key, "mods")) {
            if (has_mods || !value(s, MODS, depth + 1))
                return false;
            has_mods = true;
        } else if (schema == MOD && !strcmp(key, "name")) {
            if (has_name || !string(s, name, sizeof(name)) || !*name)
                return false;
            has_name = true;
        } else if (schema == MOD && !strcmp(key, "source")) {
            if (has_source || !string(s, source, sizeof(source)) || !*source)
                return false;
            has_source = true;
        } else if (!value(s, schema == MODS ? MOD : OTHER, depth + 1))
            return false;
        space(s);
    } while (take(s, ','));
    if (!take(s, close) || (schema == ROOT && !(has_version && has_mods)) ||
        (schema == MOD && !(has_name && has_source)))
        return false;
    if (schema == MOD && !strcmp(source, "Steam")) {
        if (s->mods->count == WR_MAX_MODS)
            return false;
        strcpy(s->mods->names[s->mods->count++], name);
    }
    return true;
}

bool profile_parse(const char *data, size_t size, SteamMods *out) {
    out->count = 0;
    if (!data || !size || size > WR_MAX_FILE)
        return false;
    const unsigned char *start = (const unsigned char *)data;
    Parser s = {start, start + size, out};
    space(&s);
    if (value(&s, ROOT, 1)) {
        space(&s);
        if (s.p == s.end)
            return true;
    }
    out->count = 0;
    return false;
}

bool selector_parse(const char *data, size_t size) {
    if (!data || !size || size > WR_MAX_SELECTOR)
        return false;
    const unsigned char *start = (const unsigned char *)data;
    Parser s = {start, start + size, NULL};
    bool version = false, dll = false;
    space(&s);
    if (!take(&s, '{'))
        return false;
    do {
        char key[sizeof("version")], path[sizeof(WR_DLL_RELATIVE_ASCII)];
        space(&s);
        if (!string(&s, key, sizeof(key)))
            return false;
        space(&s);
        if (!take(&s, ':'))
            return false;
        space(&s);
        if (!version && !strcmp(key, "version") && take(&s, '1'))
            version = true;
        else if (!dll && !strcmp(key, "dll") && string(&s, path, sizeof(path)) &&
                 !strcmp(path, WR_DLL_RELATIVE_ASCII))
            dll = true;
        else
            return false;
        space(&s);
    } while (take(&s, ','));
    if (!version || !dll || !take(&s, '}'))
        return false;
    space(&s);
    return s.p == s.end;
}
