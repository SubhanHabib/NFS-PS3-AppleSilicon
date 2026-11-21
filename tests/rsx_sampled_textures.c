/* Drive synthetic RSX commands through the SDK's recording backend. */
#define main sdk_engine_tests
#include "test_rsx_draw_engine.c"
#undef main
#include "rsx_test_programs.h"
#include "rsx_fp_decompiler.h"
#include <assert.h>

volatile int g_ab_phase;

int main(void)
{
    vm_base = calloc(1, GUEST_BYTES);
    assert(vm_base);
    ppu_vm_size = GUEST_BYTES;
    engine_up();
    u32 program[4];
    rsx_test_vp_mov_out((u8 *)program, 0, RSX_TEST_VP_SWZ_IDENT, 0, 1);
    m(0x1E9C, 0);
    for (u32 lane = 0; lane < 4; ++lane) m(0x0B80 + 4 * lane, program[lane]);

    const u32 fp_offset = 0x10000;
    u8 *fp = vm_base + fp_offset;
    m(0x08E4, fp_offset | 2u);
    bind_texture_unit(RSX_LOCATION_MAIN, TEX_OFFSET);
    rsx_test_fp_mov_r0_col0(fp, RSX_TEST_FP_SWZ_IDENT);
    draw_triangle();
    assert(stub.n_draw == 1 && !stub.bound_mask && !stub.n_texture_upload);

    rsx_test_fp_tex_r0_tc0(fp, 0);
    draw_triangle();
    assert(stub.n_draw == 2 && stub.bound_mask == 1 && stub.n_texture_upload == 1);
    u32 first = stub.bound_tex[0];
    /* The program moves in-place to another unit, whose enable is clear. */
    rsx_test_fp_tex_r0_tc0(fp, 1);
    draw_triangle();
    assert(stub.n_draw == 3 && !stub.bound_mask);
    rsx_test_fp_tex_r0_tc0(fp, 0);
    draw_triangle();
    assert(stub.bound_mask == 1 && stub.bound_tex[0] == first && stub.n_texture_upload == 1);

    /* A flow-control program keeps every unit. Check the scanner's guard
     * directly since the stub does not execute control flow. */
    rsx_test_fp_mov_r0_col0(fp, RSX_TEST_FP_SWZ_IDENT);
    rsx_test_fp_put_word(fp + 8, 1u << 31);
    assert(rsx_fp_texture_mask(fp, 16) == 0xffff);

    m(0x08E4, 0);
    draw_triangle();
    assert(stub.bound_mask == 1 && stub.bound_tex[0] == first);
    engine_down();
    free(vm_base);
    return 0;
}
