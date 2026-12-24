#pragma once
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

void wr_log(const char *format, ...);
void game_bootstrap(HMODULE sdl, const wchar_t *exe);
