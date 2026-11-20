#pragma once
#include <algorithm>
#include <bit>
#include <climits>
#include <cstdint>

namespace nfs_vmx {
inline uint16_t half(const ppu_vr &v, int i) {
    return (uint16_t(v.b[2*i]) << 8) | v.b[2*i+1];
}
inline uint32_t word(const ppu_vr &v, int i) {
    return (uint32_t(half(v, 2*i)) << 16) | half(v, 2*i+1);
}
inline void putHalf(ppu_vr &v, int i, uint16_t value) {
    v.b[2*i] = value >> 8; v.b[2*i+1] = uint8_t(value);
}
inline ppu_vr vaddcuw(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<4; ++i) out.b[4*i+3] = word(a,i) > UINT32_MAX - word(b,i);
    return out;
}
inline ppu_vr vrlh(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<8; ++i) putHalf(out,i,std::rotl(half(a,i),half(b,i)&15));
    return out;
}
inline ppu_vr vslh(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<8; ++i) putHalf(out,i,uint32_t(half(a,i)) << (half(b,i)&15));
    return out;
}
inline ppu_vr vpkswss(const ppu_vr &a, const ppu_vr &b, uint32_t &vscr) {
    ppu_vr out{};
    for (int i=0; i<8; ++i) {
        int32_t value = std::bit_cast<int32_t>(word(i<4 ? a : b, i%4));
        int32_t packed = std::clamp<int32_t>(value, INT16_MIN, INT16_MAX);
        if (value != packed) vscr |= 1;
        putHalf(out,i,uint16_t(packed));
    }
    return out;
}
}
