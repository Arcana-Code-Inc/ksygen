#pragma once
#include <cstdint>

union Value {
    int32_t i;
    float f;
    uint8_t bytes[4];
    struct { uint16_t lo, hi; } halves;
    int16_t small : 5;
};

struct Node;

struct Record {
    Value value;
    Value history[2];
    Node *next;
    const char *name;
    int &ref;
    void (*callback)(int);
    int Record::*member;
    uint8_t (*table)[4];
};

struct Packet {
    uint16_t length;
    uint8_t kind;
    uint8_t payload[];
};
