#pragma once
#include <cstdint>
enum class ItemKind : uint8_t { None = 0, Weapon = 1, Armor = 2 };
struct Item { uint32_t id; ItemKind kind; uint16_t count; };
struct Slot { char name[16]; uint8_t level; float hp; Item items[8]; };
struct SaveHeader { uint32_t magic; uint16_t version; uint64_t savedAt; };
struct SaveData {
    SaveHeader header;
    Slot slots[3];
    uint32_t flags : 3;
    uint32_t difficulty : 2;
};
