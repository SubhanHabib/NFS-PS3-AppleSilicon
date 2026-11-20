#include "RsxVolume.h"

#include <string.h>

#define NFS_VOLUME_MAX_DIM 2048u
#define NFS_VOLUME_MAX_BYTES (128u * 1024u * 1024u)

int nfs_volume_layout(NfsVolumeLayout *layout, u32 format, u32 w, u32 h,
                      u32 d, u32 mips, u32 pitch)
{
    if (!layout) return 0;
    memset(layout, 0, sizeof(*layout));
    if (!w || !h || !d || w > NFS_VOLUME_MAX_DIM || h > NFS_VOLUME_MAX_DIM ||
        d > NFS_VOLUME_MAX_DIM || pitch > 0xfffffu)
        return 0;
    if (!(format & 0x20u) && ((w & (w - 1u)) || (h & (h - 1u)) || (d & (d - 1u))))
        return 0;
    if (!mips) mips = 1;
    for (u32 i = 0; i < mips && i < RSX_MAX_TEXTURE_LEVELS; ++i) {
        NfsVolumeLevel *level = &layout->levels[i];
        rsx_texture_layout_pitched(format, w, h, pitch, &level->texels);
        rsx_tex_layout *t = &level->texels;
        if (t->compressed || !t->bytes_per_texel ||
            ((format & 0x20u) && pitch && pitch < w * t->bytes_per_texel))
            return 0;
        const u64 bytes = (u64)t->row_bytes * h * d;
        if (bytes > NFS_VOLUME_MAX_BYTES - layout->source_bytes ||
            (u64)t->dst_row_bytes * h * d > NFS_VOLUME_MAX_BYTES)
            return 0;
        level->width = w;
        level->height = h;
        level->depth = d;
        level->offset = layout->source_bytes;
        layout->source_bytes += (u32)bytes;
        ++layout->count;
        if (w == 1 && h == 1 && d == 1) break;
        if (w > 1) w >>= 1;
        if (h > 1) h >>= 1;
        if (d > 1) d >>= 1;
    }
    return 1;
}

/* RSX interleaves one bit per non-exhausted axis. A wide texel occupies
 * successive 32-bit words along X before the three axes are interleaved. */
static u32 morton3(u32 x, u32 y, u32 z, u32 w, u32 h, u32 d)
{
    u32 i = 0, bit = 0;
    while (w > 1 || h > 1 || d > 1) {
        if (w > 1) { i |= (x & 1u) << bit++; x >>= 1; w >>= 1; }
        if (h > 1) { i |= (y & 1u) << bit++; y >>= 1; h >>= 1; }
        if (d > 1) { i |= (z & 1u) << bit++; z >>= 1; d >>= 1; }
    }
    return i;
}

void nfs_volume_decode_slice(const NfsVolumeLevel *level, u32 z, const u8 *source,
                             u8 *scratch, u8 *dst, int argb_is_rgba)
{
    const u32 w = level->width, h = level->height;
    rsx_tex_layout t = level->texels;
    if (t.swizzled) {
        const u32 unit = t.bytes_per_texel > 4 ? 4 : t.bytes_per_texel;
        const u32 units = w * (t.bytes_per_texel / unit);
        for (u32 y = 0; y < h; ++y) {
            for (u32 x = 0; x < units; ++x) {
                const u32 index = morton3(x, y, z, units, h, level->depth);
                memcpy(scratch + ((size_t)y * units + x) * unit, source + (size_t)index * unit, unit);
            }
        }
        source = scratch;
        t.swizzled = 0;
        t.row_bytes = w * t.bytes_per_texel;
    } else {
        source += (size_t)z * t.row_bytes * h;
    }
    rsx_texture_decode(dst, t.dst_row_bytes, source, w, h, &t, argb_is_rgba);
}
