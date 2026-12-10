#pragma once
#include <cstdint>

struct Header {
    uint32_t magic;
    uint16_t version;
};

struct Slot {
    uint8_t used;
    uint32_t score;
};
