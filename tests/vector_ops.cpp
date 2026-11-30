// Checks the hand-written VMX lowerings in apple/VectorOps.h. Vectors hold
// raw big-endian bytes, as in the generated PPU code.
#include <cassert>
#include <cstdint>
#include <cstring>

typedef union {
    uint8_t b[16];
    uint16_t h[8];
    uint32_t w[4];
    uint64_t d[2];
    float f[4];
} ppu_vr;
#include "VectorOps.h"

using namespace nfs_vmx;

static ppu_vr bytes(uint8_t first, uint8_t step) {
    ppu_vr v{};
    for (int i = 0; i < 16; ++i) v.b[i] = uint8_t(first + i * step);
    return v;
}

static ppu_vr halves(uint16_t value) {
    ppu_vr v{};
    for (int i = 0; i < 8; ++i) putHalf(v, i, value);
    return v;
}

int main() {
    // Byte shifts use the low 3 bits of each count; 0x0B shifts by 3.
    ppu_vr a{}, n{};
    for (int i = 0; i < 16; ++i) { a.b[i] = 0x96; n.b[i] = uint8_t(i == 15 ? 0x0B : i & 7); }
    ppu_vr r = vsrb(a, n), s = vsrab(a, n), l = vslb(a, n), o = vrlb(a, n);
    for (int i = 0; i < 16; ++i) {
        int k = i == 15 ? 3 : i & 7;
        assert(r.b[i] == uint8_t(0x96 >> k));
        assert(s.b[i] == uint8_t(int8_t(0x96) >> k));
        assert(l.b[i] == uint8_t(0x96 << k));
        assert(o.b[i] == uint8_t((0x96 << k) | (0x96 >> ((8 - k) & 7))));
    }
    assert(vsrab(a, n).b[7] == 0xFF);  // -106 >> 7

    // Halfword shifts use the low 4 bits; 0x13 shifts by 3. Element 0 is the
    // most significant pair of bytes.
    ppu_vr h = halves(0x8421), c{};
    for (int i = 0; i < 8; ++i) putHalf(c, i, uint16_t(i == 7 ? 0x13 : i * 2));
    ppu_vr hr = vsrh(h, c), ha = vsrah(h, c);
    for (int i = 0; i < 8; ++i) {
        int k = i == 7 ? 3 : i * 2;
        assert(half(hr, i) == uint16_t(0x8421 >> k));
        assert(half(ha, i) == uint16_t(int16_t(0x8421) >> k));
    }
    assert(hr.b[0] == 0x84 && hr.b[1] == 0x21);

    // An unaligned 16-byte store is stvlx at ea then stvrx at ea + 16.
    for (uint32_t sh = 0; sh < 16; ++sh) {
        uint8_t ram[64];
        memset(ram, 0xEE, sizeof ram);
        ppu_vr v = bytes(0x10, 1);
        uint64_t ea = 16 + sh;
        stvlx(v, ram, ea);
        stvrx(v, ram, ea + 16);
        for (uint32_t i = 0; i < 16; ++i) assert(ram[ea + i] == 0x10 + i);
        for (uint64_t i = 0; i < 64; ++i)
            if (i < ea || i >= ea + 16) assert(ram[i] == 0xEE);
    }
    // At an aligned ea, stvrx writes nothing and stvlx writes the whole quadword.
    uint8_t ram[32];
    memset(ram, 0, sizeof ram);
    stvrx(bytes(1, 1), ram, 16);
    for (uint8_t value : ram) assert(value == 0);
    stvlx(bytes(1, 1), ram, 16);
    for (int i = 0; i < 16; ++i) assert(ram[16 + i] == 1 + i);
    // vmsumuhm: word i = c[i] + a[2i]*b[2i] + a[2i+1]*b[2i+1], wrapping at 2^32.
    ppu_vr ma{}, mb{}, mc{};
    for (int i = 0; i < 8; ++i) { putHalf(ma, i, uint16_t(0xFFFF - i)); putHalf(mb, i, uint16_t(0x8000 + i)); }
    for (int i = 0; i < 4; ++i) putWord(mc, i, i == 3 ? 0xFFFFFFFFu : 0x100u * i);
    ppu_vr ms = vmsumuhm(ma, mb, mc);
    for (int i = 0; i < 4; ++i) {
        uint64_t sum = word(mc, i) + uint64_t(0xFFFF - 2*i) * (0x8000 + 2*i) + uint64_t(0xFFFF - 2*i - 1) * (0x8000 + 2*i + 1);
        assert(word(ms, i) == uint32_t(sum));
    }
    assert(ms.b[0] == uint8_t(word(ms, 0) >> 24));
    return 0;
}
