#pragma once
#include "common.h"  // found only through the include folder of the compilation database

#ifndef SLOT_COUNT
#error "SLOT_COUNT comes from the compilation database"
#endif

struct SaveData {
    Header header;
    Slot slots[SLOT_COUNT];
#if defined(USE_EXTRA)  // defined in the entry's response file
    int extra;
#endif
#if __cplusplus >= 202002L  // the entry's /std:c++20
    char8_t tag;
#endif
};
