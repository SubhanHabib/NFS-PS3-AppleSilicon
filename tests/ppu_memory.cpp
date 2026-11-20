#include <cassert>
#include <cstdint>

static uint8_t ram[0x3000]{};
static unsigned fallbacks;
extern "C" {
uint8_t *vm_base = ram;
uint64_t g_ppu_ld_lim = sizeof(ram), g_ppu_ld32_lim = sizeof(ram);
uint64_t g_ppu_vst_lim2 = sizeof(ram) - 0x1000, g_ppu_st32_lim2 = sizeof(ram) - 0x1000;
unsigned char s_coh_bitmap[16]{};
uint8_t vm_read8(uint64_t) { ++fallbacks; return 0; }
uint16_t vm_read16(uint64_t) { ++fallbacks; return 0; }
uint32_t vm_read32(uint64_t) { ++fallbacks; return 0; }
uint64_t vm_read64(uint64_t) { ++fallbacks; return 0; }
void vm_write8(uint64_t, uint8_t) { ++fallbacks; }
void vm_write16(uint64_t, uint16_t) { ++fallbacks; }
void vm_write32(uint64_t, uint32_t) { ++fallbacks; }
void vm_write64(uint64_t, uint64_t) { ++fallbacks; }
}

#include "PpuMemory.h"
PpuStoreObserver g_ppu_store_observer{};

int main() {
    // Guest addresses wrap to 32 bits; even unaligned data remains big-endian.
    vm_write64(0x100001009ull, 0x123456789abcdef0ull);
    assert(vm_read8(0x1009) == 0x12 && vm_read16(0x100a) == 0x3456);
    assert(vm_read32(0x100d) == 0x9abcdef0 && vm_read64(0x1009) == 0x123456789abcdef0ull);
    assert(fallbacks == 0);

    vm_write8(0xfff, 1);
    vm_write32(0x2ffe, 1);
    (void)vm_read32(0x2ffe);
    vm_write16(0x107f, 1);
    auto line = 0x1800u >> 7;
    s_coh_bitmap[line >> 3] = 1u << (line & 7);
    vm_write8(0x1800, 1);
    g_ppu_store_observer.begin = 0x1900;
    g_ppu_store_observer.size = 4;
    vm_write32(0x1900, 1);
    assert(fallbacks == 6);

    g_ppu_ld32_lim = UINT32_MAX;
    g_ppu_st32_lim2 = g_ppu_vst_lim2 = UINT32_MAX;
    (void)vm_read32(0x20002008);
    vm_write32(0x20002000, 42);
    // These limits shrink on the same runtime transitions as scalar diagnostics.
    g_ppu_ld_lim = g_ppu_ld32_lim = g_ppu_vst_lim2 = 0;
    (void)vm_read8(0x1800);
    vm_write64(0x1009, 0);
    assert(fallbacks == 10);
}
