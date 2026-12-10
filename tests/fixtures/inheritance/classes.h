#pragma once
#include <cstdint>

struct Entity {
    uint32_t id;
    uint16_t flags;
};

struct Actor : Entity {
    float x, y;
};

class Player : public Actor {
public:
    uint8_t level;
private:
    uint64_t secret;
};

struct Scriptable {
    virtual ~Scriptable();
    virtual void Run();
    uint16_t script;
};

struct Npc : Scriptable {
    uint8_t mood;
};

struct PlainBase {
    uint8_t tag;
};

struct Shape : PlainBase {
    virtual double Area() const;
    double size;
};

struct Empty {};

struct Tagged : Empty, Entity {
    uint8_t extra;
};

struct Marker {};
struct Marked : Empty, Marker, Entity {
    uint8_t extra;
};

struct Scripted : Empty, Scriptable {
    uint8_t level;
};

struct OnlyTags : Empty, Marker {
    uint32_t value;
};

struct Mixin { int16_t m; };
struct Multi : Entity, Mixin { uint8_t z; };

struct Virtual : virtual Entity { uint8_t v; };

struct Shadow : Entity {
    uint32_t id;
};

struct World {
    Player player;
    Npc npc;
    Shape shape;
    Tagged tagged;
    Marked marked;
    Scripted scripted;
    OnlyTags only_tags;
    Multi multi;
    Virtual virt;
    Shadow shadow;
};

template <typename T>
struct Wrapper : Entity {
    T value;
};

template <typename B>
struct Over : B {
    uint8_t more;
};

struct Templated {
    Wrapper<double> wrapped;
    Over<Actor> over;
};
