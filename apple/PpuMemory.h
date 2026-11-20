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
}

#define vm_read8(a)      nfs_ppu::load<vm_read8>(a)
#define vm_read16(a)     nfs_ppu::load<vm_read16>(a)
#define vm_read32(a)     nfs_ppu::load<vm_read32>(a)
#define vm_read64(a)     nfs_ppu::load<vm_read64>(a)
#define vm_write8(a,v)   nfs_ppu::store<uint8_t, vm_write8>((a),(v))
#define vm_write16(a,v)  nfs_ppu::store<uint16_t, vm_write16>((a),(v))
#define vm_write32(a,v)  nfs_ppu::store<uint32_t, vm_write32>((a),(v))
#define vm_write64(a,v)  nfs_ppu::store<uint64_t, vm_write64>((a),(v))
