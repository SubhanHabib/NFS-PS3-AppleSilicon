#include "RsxTransfer.h"
#include <assert.h>
#include <stdio.h>

typedef uint32_t u32;
typedef uint8_t u8;
static uint8_t guest[4 * 1024 * 1024], *vm_base = guest;
static struct { u32 localSize; } s_config = { 1024 * 1024 };
static unsigned epoch;
static void rsx_draw_engine_data_epoch(void) { ++epoch; }
static u32 gcm_io2ea(u32 offset) { return offset; }
static u32 vm_read32(u32 addr)
{
    u32 word;
    memcpy(&word, guest + addr, 4);
    return word;
}
static u32 cellGcmResolveLocated(int local, u32 offset)
{
    if (local) return 0x200000 + offset;
    if (offset < 0x100000) return 0x100000 + offset;
    if (offset < 0x200000) return 0x300000 + (offset & 0xfffff);
    return 0;
}
#include "transfer_packet.inc"

static int packet(u32 channel, u32 method, const u32 *words, u32 n)
{
    memcpy(guest + 64, words, n * 4);
    return gcm_m2mf_packet(channel, method, 0, n, 64);
}

int main(void)
{
    /* Canonical prebound DMA. The pair alone could also configure a graphics object. */
    const u32 main_to_local[] = {NFS_RSX_MAIN_DMA, NFS_RSX_LOCAL_DMA};
    u32 copy[] = {0xffffc, 128, 0, 0, 8, 1, 0x101, 0};
    for (unsigned i = 0; i < 8; ++i)
        guest[cellGcmResolveLocated(0, copy[0] + i)] = 23 + i;
    assert(!packet(1, 0x184, main_to_local, 2));
    assert(packet(1, 0x30c, copy, 8));
    for (unsigned i = 0; i < 8; ++i) assert(guest[0x200080 + i] == 23 + i);
    /* In the reverse direction, preserve row padding and gather/scatter channels. */
    const u32 local_to_main[] = {NFS_RSX_LOCAL_DMA, NFS_RSX_MAIN_DMA};
    assert(!packet(1, 0x184, local_to_main, 2));
    u32 gather[] = {128, 16, -8, 13, 4, 2, 0x302, 0};
    for (unsigned i = 0; i < 8; ++i) guest[0x200078 + i] = 50 + i;
    assert(packet(1, 0x30c, gather, 8));
    for (unsigned i = 0; i < 4; ++i) {
        assert(guest[0x100010 + 3*i] == 23 + 2*i);
        assert(guest[0x100010 + 3*i + 1] == 0);
        assert(guest[0x100010 + 13 + 3*i] == 50 + 2*i);
    }
    /* A missing second input page leaves the valid destination unchanged. */
    const u32 bad[] = {0x1ffffc, 256, 0, 0, 8, 1, 0x101, 0};
    assert(!packet(1, 0x184, main_to_local, 2));
    memset(guest + 0x200100, 0x55, 8);
    assert(packet(1, 0x30c, bad, 8));
    assert(memcmp(guest + 0x200100, "UUUUUUUU", 8) == 0);
    /* Distinguish an explicit graphics binding and isolated NV4097 methods. */
    u32 gfx = 0x4097, object = 0x39;
    assert(!packet(0, 0, &gfx, 1));
    assert(!packet(1, 0x30c, copy, 1));
    assert(!packet(1, 0, &gfx, 1));
    assert(!packet(1, 0x30c, copy, 8));
    /* Explicit NV0039 can use a different slot and accept split register writes. */
    assert(!packet(6, 0, &object, 1));
    const u32 local_to_local[] = {NFS_RSX_LOCAL_DMA, NFS_RSX_LOCAL_DMA};
    assert(packet(6, 0x184, local_to_local, 2));
    u32 overlap[] = {128, 130, 0, 0, 6, 1, 0x101, 0};
    assert(packet(6, 0x30c, overlap, 7));
    assert(guest[0x200082] == 25);
    assert(packet(6, 0x328, overlap + 7, 1));
    for (unsigned i = 0; i < 6; ++i) assert(guest[0x200082+i] == 23+i);
    puts("NV0039 copy, readback, unmapped pages, slot binding, strides and overlap passed");
    return 0;
}
