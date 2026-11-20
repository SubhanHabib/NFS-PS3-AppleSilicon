#include "RsxVolume.h"
#include "rsx_fp_decompiler.h"
#include "rsx_test_programs.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static void linear_slices_and_mips(void)
{
    NfsVolumeLayout v;
    assert(nfs_volume_layout(&v, 0xa5, 32, 32, 32, 1, 128));
    assert(v.count == 1 && v.source_bytes == 32 * 32 * 32 * 4);
    assert(nfs_volume_layout(&v, 0xa5, 2, 3, 4, 8, 12));
    assert(v.count == 3 && v.source_bytes == 180);
    assert(v.levels[1].offset == 144 && v.levels[2].offset == 168);

    u8 raw[180], decoded[24];
    memset(raw, 0x77, sizeof raw);
    for (u32 m = 0; m < v.count; ++m) {
        const NfsVolumeLevel *level = &v.levels[m];
        for (u32 z = 0; z < level->depth; ++z) {
            for (u32 y = 0; y < level->height; ++y) {
                for (u32 x = 0; x < level->width; ++x) {
                    u8 *rgba = raw + level->offset + (z * level->height + y) * 12 + x * 4;
                    rgba[0] = 255; rgba[1] = x; rgba[2] = y; rgba[3] = z + m;
                }
            }
            nfs_volume_decode_slice(level, z, raw + level->offset, NULL, decoded, 0);
            for (u32 y = 0; y < level->height; ++y) {
                for (u32 x = 0; x < level->width; ++x) {
                    const u8 expected[] = {x, y, z + m, 255};
                    assert(memcmp(decoded + (y * level->width + x) * 4, expected, 4) == 0);
                }
            }
        }
    }
}

static void morton_slices(void)
{
    NfsVolumeLayout v;
    u8 src[16], scratch[8], dst[8];
    for (u8 i = 0; i < sizeof src; ++i) src[i] = i;
    assert(nfs_volume_layout(&v, 0x81, 4, 2, 2, 1, 0));
    assert(v.source_bytes == 16);
    const u8 expected[2][8] = {{0, 1, 8, 9, 2, 3, 10, 11},
                               {4, 5, 12, 13, 6, 7, 14, 15}};
    for (u32 z = 0; z < 2; ++z) {
        nfs_volume_decode_slice(&v.levels[0], z, src, scratch, dst, 0);
        assert(memcmp(dst, expected[z], sizeof dst) == 0);
    }
    assert(!nfs_volume_layout(&v, 0x85, 3, 2, 2, 1, 0));
    assert(!nfs_volume_layout(&v, 0xa6, 4, 4, 4, 1, 0));
    assert(!nfs_volume_layout(&v, 0xa5, 4, 4, 4, 1, 8));
    assert(!nfs_volume_layout(&v, 0xa5, 2048, 2048, 2048, 1, 0));
    assert(!nfs_volume_layout(&v, 0xa5, 4, 4, 0, 1, 0));
}

static void wide_morton_words(void)
{
    /* Four 32-bit channels per texel are interleaved as separate X words.
     * On a 2x1x2 volume, Z is the second least-significant address bit. */
    NfsVolumeLayout v;
    u8 source[64], scratch[32], dst[32];
    assert(nfs_volume_layout(&v, 0x9b, 2, 1, 2, 1, 0));
    for (u8 word = 0; word < 16; ++word) {
        const u8 bytes[] = {0, 0, 0, word};
        memcpy(source + 4 * word, bytes, 4);
    }
    const u8 words[2][8] = {{0, 1, 4, 5, 8, 9, 12, 13}, {2, 3, 6, 7, 10, 11, 14, 15}};
    for (u32 z = 0; z < 2; ++z) {
        nfs_volume_decode_slice(&v.levels[0], z, source, scratch, dst, 0);
        for (u32 i = 0; i < 8; ++i) {
            u32 value;
            memcpy(&value, dst + i * sizeof value, sizeof value);
            assert(value == words[z][i]);
        }
    }
}

static void check_shader(u32 op, u32 types, const char *sample, const char *coord)
{
    u8 code[16];
    char text[32768];
    rsx_test_fp_instr(code, RSX_TEST_FP_OPC(op) | RSX_TEST_FP_MASK_XYZW |
                      RSX_TEST_FP_INSRC_TC0 | RSX_TEST_FP_TEXU(4) | RSX_TEST_FP_END,
                      RSX_TEST_FP_SRC_INPUT | RSX_TEST_FP_SWZ_IDENT);
    assert(rsx_fp_decompile_buffered_ex(code, sizeof code, 0x40, types, text, sizeof text, NULL) == 1);
    const char *line = strstr(text, sample);
    assert(line && strstr(line, coord) && strstr(line, coord) < strchr(line, '\n'));
    if (types) {
        assert(strstr(text, "Texture3D rsx_tex4 : register(t4)"));
        assert(strstr(text, "TextureCube rsx_tex1 : register(t1)"));
        assert(strstr(text, "Texture2D   rsx_tex2 : register(t2)"));
    } else {
        assert(strstr(text, "Texture2D    rsx_tex[16] : register(t0)"));
    }
}

int main(void)
{
    linear_slices_and_mips();
    morton_slices();
    wide_morton_words();
    const u32 mixed = (1u << 20) | (1u << 1);
    check_shader(0x17, 0, "rsx_tex[4].Sample(", ").xy)");
    check_shader(0x17, mixed, "rsx_tex4.Sample(", ").xyz)");
    check_shader(0x18, mixed, "rsx_tex4.Sample(", ").xyz / ");
    check_shader(0x31, mixed, "rsx_tex4.SampleBias(", ").xyz, ");
    check_shader(0x2f, mixed, "rsx_tex4.SampleLevel(", ").xyz, ");
    return 0;
}
