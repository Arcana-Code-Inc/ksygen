#pragma once
#include <cstdint>

#pragma pack(push, 1)
struct PackedHeader {
    uint8_t kind;
    uint32_t length;
    uint16_t crc;
};
#pragma pack(pop)

#pragma pack(push, 2)
struct Pack2 {
    uint8_t a;
    uint64_t b;
    uint8_t c;
};
#pragma pack(pop)

#if defined(_MSC_VER)
#pragma pack(push, 1)
struct GnuPacked {
    uint8_t a;
    uint32_t b;
};
#pragma pack(pop)
#else
struct __attribute__((packed)) GnuPacked {
    uint8_t a;
    uint32_t b;
};
#endif

struct Container {
    uint8_t lead;
    PackedHeader header;
    Pack2 two;
    GnuPacked gnu;
};
