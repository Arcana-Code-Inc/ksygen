#pragma once
#include <array>
#include <cstdint>
#include <optional>
#include <utility>

template <typename T, int N>
struct TVec { T v[N]; };

struct Templates {
    std::array<int32_t, 4> scores;
    std::array<std::array<uint16_t, 3>, 2> table;
    std::pair<int32_t, float> pair;
    std::optional<double> best_time;
    TVec<double, 3> position;
    TVec<float, 2> uv;
    TVec<double, 3> velocity;
};
