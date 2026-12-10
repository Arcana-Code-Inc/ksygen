#pragma once
#include <cstdint>

struct HTTPServerState {
    uint32_t m_requestCount;
    uint8_t m_isOpen;
    uint64_t lastSeenAt;
    uint16_t pad_after_is_open;
    uint8_t _hidden;
    uint8_t m_;
    uint32_t Pos2D;
    uint8_t URLPath[4];
};
