#ifndef NFS_RSX_VOLUME_H
#define NFS_RSX_VOLUME_H

#include "rsx_texture_layout.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    u32 width, height, depth, offset;
    rsx_tex_layout texels;
} NfsVolumeLevel;

typedef struct {
    NfsVolumeLevel levels[RSX_MAX_TEXTURE_LEVELS];
    u32 count, source_bytes;
} NfsVolumeLayout;

/* Describes an uncompressed RSX 3D texture, including row padding and mip levels. */
int nfs_volume_layout(NfsVolumeLayout *layout, u32 format, u32 width, u32 height,
                      u32 depth, u32 mips, u32 pitch);

/* source points to the beginning of the level. scratch holds one packed source
 * slice when Morton decoding is needed. dst holds one packed host slice. */
void nfs_volume_decode_slice(const NfsVolumeLevel *level, u32 z, const u8 *source,
                             u8 *scratch, u8 *dst, int argb_is_rgba);

#ifdef __cplusplus
}
#endif
#endif
