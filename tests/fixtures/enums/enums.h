#pragma once
#include <cstdint>

enum class ItemKind : uint8_t { None = 0, Weapon = 1, Armor = 2 };

enum EItemType { EItemType_Weapon, EItemType_Shield, EItemType_Potion };

enum Rarity : int16_t { RARITY_COMMON = -1, RARITY_RARE = 1, RARITY_EPIC = 2 };

enum class Element : uint32_t { Fire = 1, Water = 2, Earth = 4, Wind = 8 };

enum class Direction : int8_t { North, East, South, West, Up = 0, Down = 1 };

enum Plain { PlainA, PlainB };

struct Inventory {
    ItemKind kind;
    EItemType type;
    Rarity rarity;
    Element elements;
    Direction facing;
    Plain plain;
    ItemKind slots[4];
};
