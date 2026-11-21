#include "spu_helpers.h"
#include <assert.h>
#include <string.h>

// Define this before the optimized header so it calls the SDK's scalar helper.
static __attribute__((noinline)) u128 reference_compare(u128 a, u128 b) {
    return spu_fcgt(a, b);
}

#include "SpuFloatCompare.h"
#ifndef spu_fcgt
#error "The ARM64 production override must be active in this test."
#endif

int g_spu_xfloat;

static void check(u128 a, u128 b) {
    u128 expected = reference_compare(a, b);
    u128 actual = spu_fcgt(a, b);
    assert(memcmp(&actual, &expected, sizeof expected) == 0);
}

int main(void) {
    const uint32_t edges[] = {
        0, 1, 0x007fffff, 0x00800000, 0x3f800000, 0x7f7fffff,
        0x7f800000, 0x7f800001, 0x7fc00000, 0x7fffffff,
        0x80000000, 0x80000001, 0x807fffff, 0x80800000, 0xbf800000,
        0xff7fffff, 0xff800000, 0xff800001, 0xffc00000, 0xffffffff,
    };
    const unsigned count = sizeof edges / sizeof edges[0];
    uint64_t initial_fpcr;
    __asm__ volatile("mrs %0, fpcr" : "=r"(initial_fpcr));
    uint32_t seed = 20261121;
    for (unsigned mode = 0; mode < 8; ++mode) {
        // FPCR bits 22–23 select rounding. Bit 24 flushes subnormal operands.
        uint64_t fpcr = (initial_fpcr & ~(7ull << 22)) | ((uint64_t)mode << 22);
        __asm__ volatile("msr fpcr, %0\n\tisb" :: "r"(fpcr) : "memory");
        for (g_spu_xfloat = 0; g_spu_xfloat <= 1; ++g_spu_xfloat) {
            for (unsigned i = 0; i < count; ++i) {
                for (unsigned j = 0; j < count; ++j) {
                    u128 a, b;
                    for (unsigned lane = 0; lane < 4; ++lane) {
                        a._u32[lane] = edges[(i + lane) % count];
                        b._u32[lane] = edges[(j + lane * 3) % count];
                    }
                    check(a, b);
                }
            }
            for (unsigned i = 0; i < 16384; ++i) {
                u128 a, b;
                for (unsigned lane = 0; lane < 4; ++lane) {
                    seed = 1664525u * seed + 1013904223u;
                    a._u32[lane] = seed;
                    seed = 1664525u * seed + 1013904223u;
                    b._u32[lane] = seed;
                }
                check(a, b);
            }
        }
    }
    __asm__ volatile("msr fpcr, %0\n\tisb" :: "r"(initial_fpcr) : "memory");
    return 0;
}
