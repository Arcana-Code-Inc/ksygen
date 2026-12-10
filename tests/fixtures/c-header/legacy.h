#ifndef LEGACY_H
#define LEGACY_H
#include <stdint.h>
#include <stdbool.h>

typedef enum { COLOR_RED, COLOR_GREEN, COLOR_BLUE } Color;

typedef struct Point {
    int32_t x;
    int32_t y;
} Point;

typedef struct {
    Point origin;
    Color color;
    bool visible;
    char label[12];
    struct Point corners[4];
} Shape;

#endif
