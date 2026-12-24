#include "runtime.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static SteamMods required, available;

static bool parse(const char *json) {
    return profile_parse(json, strlen(json), &required);
}

static void profiles(void) {
    const char valid[] =
        "{\"mods\":[{\"name\":\"42\",\"source\":\"St\\u0065am\"},"
        "{\"source\":\"Local\",\"name\":\"中文\"},"
        "{\"source\":\"Steam\",\"n\\u0061me\":\"中\\u6587\\ud83c\\udf19\\/\\\\\\\"\"}],"
        "\"meta\":[-0.123E+2,true,false,null,{\"mods\":42}],\"version\":1}\r\n";
    assert(parse(valid));
    assert(required.count == 2);
    assert(!strcmp(required.names[0], "42"));
    assert(!strcmp(required.names[1], "中文🌙/\\\""));
    for (size_t i = 0; i < sizeof(valid) - 4; ++i) {
        assert(!profile_parse(valid, i, &required));
        assert(!required.count);
    }
    assert(parse("{\"version\":1,\"mods\":[]}"));
    assert(!required.count);
    assert(parse("{\"version\":1,\"mods\":[{\"source\":\"steam\",\"name\":\"9\"}]}"));
    assert(!required.count);
    const char *invalid[] = {
        "",
        "{}",
        "[]",
        "{\"version\":1}",
        "{\"mods\":[]}",
        "{\"version\":10,\"mods\":[]}",
        "{\"version\":1.0,\"mods\":[]}",
        "{\"version\":\"1\",\"mods\":[]}",
        "{\"version\":1,\"version\":1,\"mods\":[]}",
        "{\"version\":1,\"mods\":[],\"m\\u006fds\":[]}",
        "{\"version\":1,\"mods\":{}}",
        "{\"version\":1,\"mods\":[]}null",
        "{\"version\":1,\"mods\":[null]}",
        "{\"version\":1,\"mods\":[,]}",
        "{\"version\":1,\"mods\":[{\"source\":\"Steam\"}]}",
        "{\"version\":1,\"mods\":[{\"name\":\"2\",\"source\":5}]}",
        "{\"version\":1,\"mods\":[{\"source\":\"Steam\",\"name\":\"\"}]}",
        "{\"version\":1,\"mods\":[{\"source\":\"Steam\",\"name\":1}]}",
        "{\"version\":1,\"mods\":[{\"source\":\"Steam\",\"name\":\"1\",\"name\":\"2\"}]}",
        "{\"version\":1,\"mods\":[{\"source\":\"Steam\",\"name\":\"1\"},]}",
    };
    for (size_t i = 0; i < sizeof(invalid) / sizeof(*invalid); ++i) {
        assert(!parse(invalid[i]));
        assert(!required.count);
    }
    const char *bad_values[] = {"01",
                                "1e+",
                                "-.2",
                                "1.",
                                "falsee",
                                "[0,]",
                                "{\"x\":1,}",
                                "\"a\nb\"",
                                "\"\\u0000\"",
                                "\"\\ud800\"",
                                "\"\\udc00\"",
                                "\"\\ud800\\u1234\"",
                                "\"\\q\"",
                                "\"\xc0\x80\"",
                                "\"\xed\xa0\x80\"",
                                "\"\xe0\x80\x80\"",
                                "\"\xf4\x90\x80\x80\"",
                                "\"\x80\"",
                                "\"\xf1\x80\"",
                                "\"\xf0\x80\x80\x80\""};
    static char buf[WR_MAX_FILE + 2];
    for (size_t i = 0; i < sizeof(bad_values) / sizeof(*bad_values); ++i) {
        sprintf(buf, "{\"version\":1,\"mods\":[],\"extra\":%s}", bad_values[i]);
        assert(!parse(buf));
    }
    sprintf(buf, "{\"version\":1,\"mods\":[{\"source\":\"Steam\",\"name\":\"%0128d\"}]}", 0);
    assert(!parse(buf));
    size_t pos = sprintf(buf, "{\"version\":1,\"mods\":[],\"a\":");
    memset(buf + pos, '[', 40);
    buf[pos + 40] = '0';
    memset(buf + pos + 41, ']', 40);
    strcpy(buf + pos + 81, "}");
    assert(!parse(buf));
    pos = sprintf(buf, "{\"version\":1,\"mods\":[");
    for (int i = 0; i <= WR_MAX_MODS; ++i) {
        pos += sprintf(buf + pos, "%s{\"source\":\"Steam\",\"name\":\"%d\"}", i ? "," : "", i);
        if (i + 1 == WR_MAX_MODS) {
            strcpy(buf + pos, "]}");
            assert(parse(buf) && required.count == WR_MAX_MODS);
        }
    }
    strcpy(buf + pos, "]}");
    assert(!parse(buf) && !required.count);
    pos = sprintf(buf, "{\"version\":1,\"mods\":[]}");
    memset(buf + pos, ' ', sizeof(buf) - pos);
    assert(profile_parse(buf, WR_MAX_FILE, &required));
    assert(!profile_parse(buf, WR_MAX_FILE + 1, &required));
    puts("profile: UTF-8, escapes, schema, truncation, limits OK");
}

static Runtime armed(void) {
    Runtime r = {0};
    assert(runtime_step(&r, 21, 1, 0, true) == PASS);
    assert(!runtime_arm(&r, &required));
    assert(runtime_begin(&r) && !runtime_begin(&r));
    assert(runtime_step(&r, 21, 1, 0, true) == PASS);
    assert(!runtime_arm(&r, &available));
    assert(runtime_arm(&r, &required));
    assert(runtime_step(&r, 0, 21, 0, true) == PASS);
    assert(runtime_step(&r, 21, 2, 0, true) == PASS);
    assert(runtime_step(&r, 20, 1, 0, true) == PASS && r.phase == ARMED);
    return r;
}

static void cancelled(Runtime *r, Reason why) {
    assert(!runtime_begin(r) && !runtime_arm(r, &required));
    assert(runtime_step(r, 21, 1, 20000, true) == CANCEL);
    assert(runtime_step(r, 0, 21, 30000, false) == CANCEL);
    assert(runtime_validate(r, &required) == CANCEL);
    assert(r->phase == ABORTING && r->reason == why);
}

static void states(void) {
    required.count = 2;
    strcpy(required.names[0], "42");
    strcpy(required.names[1], "123");
    Runtime r = armed();
    assert(runtime_step(&r, 21, 1, 100, true) == READ_LIST && r.phase == VALIDATING);
    available.count = 3;
    strcpy(available.names[0], "123");
    strcpy(available.names[1], "999");
    strcpy(available.names[2], "42");
    assert(runtime_validate(&r, &available) == PASS && r.phase == RELEASED);
    assert(runtime_step(&r, 21, 1, 50000, false) == PASS && !runtime_begin(&r));
    available.count = 0;
    r = armed();
    assert(runtime_step(&r, 21, 1, 100, false) == HOLD && r.phase == WAITING_WORKSHOP);
    assert(runtime_step(&r, 21, 1, 2099, false) == HOLD);
    assert(runtime_step(&r, 21, 1, 2100, false) == LOG_WAIT);
    assert(runtime_step(&r, 21, 1, 2101, false) == HOLD);
    assert(runtime_step(&r, 21, 1, 4100, false) == LOG_WAIT);
    assert(runtime_step(&r, 21, 1, 15099, true) == READ_LIST);
    assert(runtime_validate(&r, &required) == PASS);
    r = armed();
    assert(runtime_step(&r, 21, 1, 100, true) == READ_LIST);
    available.count = 2;
    assert(runtime_validate(&r, &available) == CANCEL && !strcmp(r.missing, "42"));
    cancelled(&r, MISSING_MOD);
    available.count = 0;
    r = armed();
    assert(runtime_step(&r, 21, 1, 0, true) == READ_LIST);
    assert(runtime_validate(&r, NULL) == CANCEL);
    cancelled(&r, BAD_LIST);
    r = armed();
    assert(runtime_step(&r, 21, 1, 1, false) == HOLD);
    assert(runtime_step(&r, 21, 1, 15001, true) == CANCEL);
    cancelled(&r, TIMEOUT);
    r = armed();
    assert(runtime_step(&r, 21, 1, 200, false) == HOLD);
    assert(runtime_step(&r, 21, 2, 300, false) == CANCEL);
    cancelled(&r, BAD_STATE);
    puts("runtime: trigger, immediate/delayed release, missing, timeout, permanent abort OK");
}

int main(void) {
    profiles();
    states();
    return 0;
}
