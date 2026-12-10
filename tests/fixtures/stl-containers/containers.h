#pragma once
#include <cstdint>
#include <deque>
#include <list>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

struct Item {
    uint32_t id;
    uint16_t count;
};

struct Inventory {
    uint32_t version;
    std::string name;
    std::vector<Item> items;
    std::vector<bool> unlocked;
    std::map<uint32_t, std::string> labels;
    std::unordered_map<std::string, int32_t> counters;
    std::unique_ptr<Item> held;
    std::shared_ptr<Item> shared;
    std::weak_ptr<Item> watched;
    std::pair<std::string, uint8_t> named;
    std::string history[2];
    uint8_t slot;
};

struct Journal {
    std::u16string title;
    std::wstring_view tag;
    std::deque<int32_t> queue;
    std::list<Item> recent;
    std::set<uint64_t> seen;
    std::multimap<int32_t, Item> by_kind;
    std::unordered_set<uint32_t> ids;
};
