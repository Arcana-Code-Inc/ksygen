#pragma once
#include <cstdint>
#include <cstddef>

typedef float Vec3[3];

struct Arrays {
    uint8_t raw[5];
    unsigned char bytes[3];
    std::byte blob[4];
    int8_t deltas[4];
    bool flags[3];
    int32_t grid[2][3];
    Vec3 position;
    double matrix[2][2][2];
    char name[16];
    wchar_t wide_name[8];
    char16_t utf16_name[4];
    char32_t utf32_name[2];
};
