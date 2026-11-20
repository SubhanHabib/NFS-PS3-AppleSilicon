#pragma once
#include <stdint.h>

typedef struct NfsMpegVideo NfsMpegVideo;
typedef struct {
    uint32_t addr, size;
    uint64_t pts, dts, user;
    int width, height;
    uint8_t rate_code, picture_type, progressive;
} NfsMpegInfo;

NfsMpegVideo *nfs_mpeg_open(void);
void nfs_mpeg_close(NfsMpegVideo *v);
void nfs_mpeg_reset(NfsMpegVideo *v);
// Returns the number of newly available pictures, or an AVERROR.
int nfs_mpeg_send(NfsMpegVideo *v, const uint8_t *bytes, const NfsMpegInfo *info);
int nfs_mpeg_peek(NfsMpegVideo *v, NfsMpegInfo *info);
int nfs_mpeg_take(NfsMpegVideo *v, uint8_t *dst, uint64_t available, unsigned format, unsigned matrix, uint8_t alpha);
