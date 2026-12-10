#pragma once
#include <cstdint>

// Types without a portable layout. libclang reads the real ones on every target. cl has none
// of them, so when cl compiles the layout checks it gets stand-ins of the same size and
// alignment, and the record's layout is still checked.
#if defined(_MSC_VER) && !defined(__clang__)
struct float4 { float v[4]; };
struct int128 { uint64_t lo, hi; };
typedef int32_t int24;
#else
typedef float float4 __attribute__((ext_vector_type(4)));
typedef __int128 int128;
typedef _BitInt(24) int24;
#endif

struct Special {
    static const int kVersion = 3;
    static int counter;
    uint32_t id;
    alignas(16) float4 simd;
    alignas(16) int128 big;
    int24 odd;
    long double precise;
    void Update();
    int Get() const { return 0; }
    constexpr static uint8_t kLimit = 9;
    enum { kLocal = 4 } local;
    wchar_t wide[4];
    char32_t utf32;
};
