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
inline void putWord(ppu_vr &v, int i, uint32_t value) {
    putHalf(v, 2*i, uint16_t(value >> 16)); putHalf(v, 2*i+1, uint16_t(value));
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
// Per-element shifts and rotates. Only the low 3 (byte) or 4 (halfword)
// bits of each b element are used.
inline ppu_vr vslb(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<16; ++i) out.b[i] = uint8_t(a.b[i] << (b.b[i]&7));
    return out;
}
inline ppu_vr vsrb(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<16; ++i) out.b[i] = a.b[i] >> (b.b[i]&7);
    return out;
}
inline ppu_vr vsrab(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<16; ++i) out.b[i] = uint8_t(std::bit_cast<int8_t>(a.b[i]) >> (b.b[i]&7));
    return out;
}
inline ppu_vr vrlb(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<16; ++i) out.b[i] = std::rotl(a.b[i], b.b[i]&7);
    return out;
}
inline ppu_vr vsrh(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<8; ++i) putHalf(out,i,half(a,i) >> (half(b,i)&15));
    return out;
}
inline ppu_vr vsrah(const ppu_vr &a, const ppu_vr &b) {
    ppu_vr out{};
    for (int i=0; i<8; ++i) putHalf(out,i,uint16_t(std::bit_cast<int16_t>(half(a,i)) >> (half(b,i)&15)));
    return out;
}
// Cell unaligned stores, the mirror of lvlx and lvrx. The low 4 bits of ea
// split the aligned quadword: stvlx writes s[0..15-sh] from ea to the end of
// it, stvrx writes s[16-sh..15] from its start up to ea. Neither crosses it.
inline void stvlx(const ppu_vr &s, uint8_t *base, uint64_t ea) {
    uint32_t sh = ea & 15;
    uint8_t *m = base + uint32_t(ea & ~0xFULL);
    for (uint32_t i=0; sh+i < 16; ++i) m[sh+i] = s.b[i];
}
inline void stvrx(const ppu_vr &s, uint8_t *base, uint64_t ea) {
    uint32_t sh = ea & 15;
    uint8_t *m = base + uint32_t(ea & ~0xFULL);
    for (uint32_t i=0; i < sh; ++i) m[i] = s.b[16-sh+i];
}
// Multiply-sum unsigned halfwords, modulo: each word of c plus the products of
// the two halfword pairs in the same word of a and b. No saturation, no VSCR.
inline ppu_vr vmsumuhm(const ppu_vr &a, const ppu_vr &b, const ppu_vr &c) {
    ppu_vr out{};
    for (int i=0; i<4; ++i)
        putWord(out, i, word(c,i) + uint32_t(half(a,2*i)) * half(b,2*i) + uint32_t(half(a,2*i+1)) * half(b,2*i+1));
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
