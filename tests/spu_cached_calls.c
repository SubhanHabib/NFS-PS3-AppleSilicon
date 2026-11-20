#include "spu_recomp.h"
#include <assert.h>
#include <string.h>

void example_rc_spu_func_00000100(spu_context *);
static const void *const *registered;
int g_spu_xfloat;

void spu_rc_add_pairs(const void *const *pairs, unsigned count) {
    assert(count == 1);
    registered = pairs;
}

u128 test_read_channel(spu_context *ctx, uint32_t channel) {
    assert(channel == SPU_RdSigNotify1);
    assert(ctx->gpr[6]._u32[0] == 14);
    ctx->gpr[6]._u32[0] = 22;
    return (u128){ ._u32 = {spu_channel_read(&ctx->ch_sig_notify[0]), 0, 0, 0} };
}

int main(void) {
    static spu_context reference, cached;
    assert(registered && registered[0] == (const void *)example_spu_func_00000100);
    assert(registered[1] == (const void *)example_rc_spu_func_00000100);
    for (unsigned i = 0; i < 256; ++i) {
        g_spu_xfloat = i % 2;
        spu_context_init(&reference, 0);
        for (unsigned reg = 0; reg < 128; ++reg)
            for (unsigned lane = 0; lane < 4; ++lane)
                reference.gpr[reg]._u32[lane] = i * 137u + reg * 17u + lane;
        reference.gpr[6]._u32[0] = 7;
        reference.gpr[10]._u32[0] = 0x7fc00000u;
        reference.gpr[11]._f32[0] = 1.0f;
        spu_channel_write(&reference.ch_sig_notify[0], i);
        cached = reference;
        cached.ls = cached.ls_store;
        example_spu_func_00000100(&reference);
        example_rc_spu_func_00000100(&cached);
        assert(!memcmp(reference.gpr, cached.gpr, sizeof reference.gpr));
        assert(cached.gpr[7]._u32[0] == 22 + i);
        assert(cached.gpr[9]._u32[0] == (g_spu_xfloat ? UINT32_MAX : 0));
        assert(!reference.ch_sig_notify[0].count && !cached.ch_sig_notify[0].count);
    }
    return 0;
}
