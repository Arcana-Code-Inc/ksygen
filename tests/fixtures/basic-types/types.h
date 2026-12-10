#pragma once
#include <cstdint>
#include <cstddef>

typedef uint32_t ItemId;
using Score = int64_t;

struct BasicTypes {
    int8_t i8;
    uint8_t u8;
    int16_t i16;
    uint16_t u16;
    int32_t i32;
    uint32_t u32;
    int64_t i64;
    uint64_t u64;
    short s;
    unsigned short us;
    int i;
    unsigned int ui;
    long l;
    unsigned long ul;
    long long ll;
    unsigned long long ull;
    float f;
    double d;
    long double ld;
    bool b;
    char c;
    signed char sc;
    unsigned char uc;
    wchar_t wc;
    char16_t c16;
    char32_t c32;
    ItemId item;
    Score score;
    size_t size;
};
