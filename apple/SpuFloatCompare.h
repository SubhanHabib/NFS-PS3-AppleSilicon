#pragma once

#include "spu_helpers.h"
#include "spu_helpers_vec.h"

#if defined(__aarch64__) && defined(SPU__VECARGS)
static inline float32x4_t nfs_spu_compare_operand(uint32x4_t bits, uint32x4_t negative_limit,
                                                  int32x4_t positive_limit) {
    uint32x4_t limited = vminq_u32(bits, negative_limit);
    return vreinterpretq_f32_s32(vminq_s32(vreinterpretq_s32_u32(limited), positive_limit));
}

// The SPU compares extended exponents as signed FLT_MAX when XFLOAT is on.
// With it off, the two integer limits pass every raw IEEE bit pattern through.
static inline uint32x4_t nfs_spu_fcgt(uint32x4_t a, uint32x4_t b) {
    uint32_t limit = g_spu_xfloat ? 0x7f7fffffu : 0x7fffffffu;
    uint32x4_t negative_limit = vdupq_n_u32(limit | 0x80000000u);
    int32x4_t positive_limit = vdupq_n_s32((int32_t)limit);
    return vcgtq_f32(nfs_spu_compare_operand(a, negative_limit, positive_limit),
                     nfs_spu_compare_operand(b, negative_limit, positive_limit));
}

#undef spu_fcgt
#define spu_fcgt(a, b) SPU__VR(nfs_spu_fcgt(SPU__NA(a), SPU__NA(b)))
#endif
