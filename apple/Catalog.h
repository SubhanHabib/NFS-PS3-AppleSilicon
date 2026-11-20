#pragma once
#include "disc_import.h"
struct Game {
    const char *title;
    const char *id;
    decltype(di_probe) *probe;
    decltype(di_import) *importData;
    decltype(di_installed) *installed;
    void (*selectCode)();
};
extern const Game games[];
extern const unsigned gameCount;
