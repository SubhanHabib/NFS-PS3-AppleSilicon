#pragma once

#include <cstdint>
#include <cstring>
#include "ppu_store_observer.h"

// The generated title header declares vm_read* and vm_write* before this file.
extern "C" {
extern uint8_t *vm_base;
extern uint64_t g_ppu_ld_lim, g_ppu_ld32_lim, g_ppu_vst_lim2, g_ppu_st32_lim2;
extern unsigned char s_coh_bitmap[];
}

namespace nfs_ppu {
template<class T> inline T swap_bytes(T value) {
    if constexpr (sizeof(T) == 8) return __builtin_bswap64(value);
    if constexpr (sizeof(T) == 4) return __builtin_bswap32(value);
    if constexpr (sizeof(T) == 2) return __builtin_bswap16(value);
    return value;
}

// The SDK maintains these limits. Zero sends every access through the runtime,
// including initialisation, debug watches and the special GCM/SPU registers.
template<auto slow> inline auto load(uint64_t ea) {
    using T = decltype(slow(ea));
    uint32_t a = static_cast<uint32_t>(ea);
    uint64_t limit = g_ppu_ld_lim;
    if constexpr (sizeof(T) == 4) {
        limit = g_ppu_ld32_lim;
        if (a == 0x20002008u) return slow(ea); // poll the RSX reference register
    }
    if (uint64_t(a) + sizeof(T) > limit) return slow(ea);
    T raw;
    std::memcpy(&raw, vm_base + a, sizeof(raw));
    return swap_bytes(raw);
}

template<class T, auto slow> inline void store(uint64_t ea, T value) {
    uint32_t a = static_cast<uint32_t>(ea);
    // g_ppu_vst_lim2 also disables the direct path for DEP_TRACE. Subtraction
    // excludes the null page, using the same rebased bound as the SDK.
    uint64_t end = uint64_t(a - 0x1000u) + sizeof(T);
    if (end > g_ppu_vst_lim2) return slow(ea, value);
    if constexpr (sizeof(T) == 4) {
        if (end > g_ppu_st32_lim2 || a == 0x20002000u ||
            a - g_ppu_store_observer.begin < g_ppu_store_observer.size)
            return slow(ea, value);
    }
    // An SPU reservation or a store spanning two reservation lines requires
    // the runtime's coherent write. Reservation bits are shared across threads.
    uint32_t line = a >> 7;
    if ((a & 127u) + sizeof(T) > 128 ||
        (__atomic_load_n(&s_coh_bitmap[line >> 3], __ATOMIC_RELAXED) & (1u << (line & 7))))
        return slow(ea, value);
    T raw = swap_bytes(value);
    std::memcpy(vm_base + a, &raw, sizeof(raw));
}

// lfs and stfs move bits the way the PPU does (PowerISA Book I 4.6.2, 4.6.3).
// A host float conversion would quiet a signalling NaN and round where the
// PPU truncates, so a 32-bit value copied through a float register could come
// back with bit 22 set. tools/ppu_scalar.py emits the calls.
inline uint64_t single_bits(uint32_t word) {
    uint64_t sign = uint64_t(word & 0x80000000u) << 32;
    uint32_t exp = (word >> 23) & 0xFFu, frac = word & 0x7FFFFFu;
    if (exp == 0xFFu) return sign | 0x7FF0000000000000ull | uint64_t(frac) << 29;
    if (exp) return sign | uint64_t(exp + 896) << 52 | uint64_t(frac) << 29;
    if (!frac) return sign;
    int shift = __builtin_clz(frac) - 8;  // normalise a denormal single
    return sign | uint64_t(897 - shift) << 52 | uint64_t((frac << shift) & 0x7FFFFFu) << 29;
}

inline uint32_t stfs_word(uint64_t bits) {
    uint32_t exp = uint32_t(bits >> 52) & 0x7FFu, sign = uint32_t(bits >> 32) & 0x80000000u;
    if (exp > 896 || !(bits << 1))
        return (uint32_t(bits >> 32) & 0xC0000000u) | (uint32_t(bits >> 29) & 0x3FFFFFFFu);
    if (exp < 874) return sign;  // undefined in the ISA; store a signed zero
    uint64_t mant = (1ull << 52) | (bits & 0xFFFFFFFFFFFFFull);
    return sign | (uint32_t(mant >> (29 + 897 - exp)) & 0x7FFFFFu);  // denormalise
}
}

#define vm_read8(a)      nfs_ppu::load<vm_read8>(a)
#define vm_read16(a)     nfs_ppu::load<vm_read16>(a)
#define vm_read32(a)     nfs_ppu::load<vm_read32>(a)
#define vm_read64(a)     nfs_ppu::load<vm_read64>(a)
#define vm_write8(a,v)   nfs_ppu::store<uint8_t, vm_write8>((a),(v))
#define vm_write16(a,v)  nfs_ppu::store<uint16_t, vm_write16>((a),(v))
#define vm_write32(a,v)  nfs_ppu::store<uint32_t, vm_write32>((a),(v))
#define vm_write64(a,v)  nfs_ppu::store<uint64_t, vm_write64>((a),(v))
