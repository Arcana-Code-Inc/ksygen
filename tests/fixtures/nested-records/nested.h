#pragma once
#include <cstdint>

namespace game {

struct Position { float x, y, z; };

struct Actor {
    struct Stats { uint16_t hp; uint16_t mp; };

    uint32_t id;
    Position position;
    Stats stats;
    struct { uint8_t r, g, b, a; } color;
    struct { uint8_t level; uint8_t rank; };
    union {
        uint32_t value;
        float ratio;
    };
    Position waypoints[2];
};

}  // namespace game
