#pragma once
// Uses only types from types.yaml: their declarations come from the map's stubs.

struct Color { uint8 r, g, b, a; };  // declared here; the map writes it as bytes
typedef unsigned short ItemCount;    // declared here; the map writes it as u2

namespace game {

struct GAME_API Item {
    CLASS_BODY()
    PROPERTY(Save) Guid id;
    PROPERTY(Save) ItemCount count;
    uint8 flags;
};

struct GAME_API SaveSlot {
    CLASS_BODY()
    int32 version;
    engine::EntityId owner;
    Vec3 position;
    Bounds area;
    Tag label;
    FixedArray<Item, 4> hotbar;
    FixedArray<int32, 3> scores[2];
    DynArray<Item> inventory;
    Color tint;
    uint16 checksum;
};

}  // namespace game
