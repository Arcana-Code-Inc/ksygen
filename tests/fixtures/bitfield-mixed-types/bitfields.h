#pragma once
#include <cstdint>

enum class Mode : uint8_t { Off = 0, Slow = 1, Fast = 2 };

struct F {
    uint8_t a : 4;
    uint32_t b : 4;
    uint8_t c;
};

struct Flags {
    uint16_t visible : 1;
    uint16_t locked : 1;
    uint16_t : 2;
    uint16_t layer : 4;
    int16_t offset : 5;
    Mode mode : 2;
    bool dirty : 1;
    uint32_t : 0;
    uint32_t counter : 20;
    uint8_t tail;
};
