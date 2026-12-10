#pragma once
#include <cstdint>

struct alignas(16) Vec4 {
    float x, y, z, w;
};

struct Particle {
    uint8_t alive;
    Vec4 position;
    alignas(8) uint16_t id;
    uint8_t tail;
};

#ifdef _MSC_VER
struct __declspec(align(32)) Block {
    uint32_t value;
};
#else
struct __attribute__((aligned(32))) Block {
    uint32_t value;
};
#endif

struct Holder {
    uint8_t first;
    Block block;
};

struct Root {
    Particle particle;
    Holder holder;
};
